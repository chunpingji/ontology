import asyncio
import json
import logging
import time
from uuid import uuid4

from . import nlp, semantic, vocabulary
from .documents import Unit, read_units
from .store import database, now, pack, save_candidate, snapshot, store_units

log = logging.getLogger(__name__)


def claim(owner):
    with database(True) as con:
        task = con.execute(
            # Keep older workers sharing this DB from taking a newer rule version.
            """SELECT * FROM tasks WHERE status IN ('queued','queued_v2','queued_graph','queued_open','queued_ontology','queued_ie2','queued_ie3') OR
            (status IN ('running','running_v2','running_graph','running_open','running_ontology','running_ie2','running_ie3') AND lease<?) ORDER BY seq LIMIT 1""",
            (time.time(),),
        ).fetchone()
        if not task:
            return None
        con.execute(
            "UPDATE tasks SET status=?,owner=?,lease=? WHERE id=?",
            (
                task["status"].replace("queued", "running"),
                owner,
                time.time() + 90,
                task["id"],
            ),
        )
        con.execute(
            "UPDATE task_docs SET status='queued' WHERE task=? AND status='running'",
            (task["id"],),
        )
        return dict(task)


def owns(con, task, owner):
    return (
        con.execute(
            "SELECT 1 FROM tasks WHERE id=? AND owner=? AND status IN ('running','running_v2','running_graph','running_open','running_ontology','running_ie2','running_ie3')",
            (task, owner),
        ).fetchone()
        is not None
    )


def problem(exc):
    return (str(exc) or type(exc).__name__)[:500]


def reuse_result(con, task):
    key = task["id"]
    # Corpus scores depend on every input document. Match both sides of the set.
    previous = con.execute(
        """SELECT t.id FROM tasks t WHERE library=? AND kind=? AND version=? AND mode=?
           AND config=? AND status='complete'
           AND NOT EXISTS(SELECT document FROM task_docs WHERE task=t.id EXCEPT SELECT document FROM task_docs WHERE task=?)
           AND NOT EXISTS(SELECT document FROM task_docs WHERE task=? EXCEPT SELECT document FROM task_docs WHERE task=t.id)
           ORDER BY seq DESC LIMIT 1""",
        (
            task["library"],
            task["kind"],
            task["version"],
            task["mode"],
            task["config"],
            key,
            key,
        ),
    ).fetchone()
    if previous is None:
        return False
    source = previous[0]
    con.execute(
        """UPDATE task_docs AS dst SET status='complete', error=NULL,
                graph=(SELECT graph FROM task_docs WHERE task=? AND document=dst.document)
                WHERE dst.task=?""",
        (source, key),
    )
    con.execute(
        """INSERT OR IGNORE INTO task_candidates
                SELECT ?,candidate,score,method,advice FROM task_candidates WHERE task=?""",
        (key, source),
    )
    con.execute("INSERT INTO task_reuse VALUES(?,?)", (key, source))
    con.execute(
        "UPDATE tasks SET status='complete',finished=?,error=NULL,owner=NULL,lease=0 WHERE id=?",
        (now(), key),
    )
    return True


def run(task, owner):
    key = task["id"]
    config = json.loads(task["config"])
    with database(True) as con:
        if not owns(con, key, owner) or reuse_result(con, task):
            return
    with database() as con:
        records = snapshot(con, task["library"], task["version"])
        entries, suppressed, codes = (), frozenset(), {}
        if "lexicons" in config:
            entries, suppressed = vocabulary.resolve(
                con, config["lexicons"], records, codes
            )
        if task["kind"] == "graph":
            semantic.annotate(records, config.get("type_catalog", {}))
        files = con.execute(
            """SELECT d.id,d.corpus_version,td.status,v.error FROM task_docs td JOIN document_sources d ON d.id=td.document
            JOIN corpus_versions v ON v.id=d.corpus_version
            WHERE td.task=? ORDER BY td.rowid""",
            (key,),
        ).fetchall()
    parsed, sources = {}, {}

    def failed(doc, exc):
        log.warning("Task %s document %s failed: %s", key, doc, problem(exc))
        with database(True) as con:
            if owns(con, key, owner):
                con.execute(
                    "UPDATE task_docs SET status='failed',error=? WHERE task=? AND document=?",
                    (problem(exc), key, doc),
                )

    try:
        for file in files:
            if file["status"] == "failed":
                continue
            if file["status"] == "complete" and task["kind"] == "graph":
                continue
            doc = file["id"]
            try:
                if file["status"] != "complete":
                    with database(True) as con:
                        if not owns(con, key, owner):
                            return
                        con.execute(
                            "UPDATE task_docs SET status='running',error=NULL WHERE task=? AND document=?",
                            (key, doc),
                        )
                if file["error"]:
                    raise ValueError(file["error"])
                with database() as con:
                    units = [
                        Unit(*row)
                        for row in con.execute(
                            "SELECT code,location,text FROM corpus_units WHERE version=? ORDER BY rowid",
                            (file["corpus_version"],),
                        )
                    ]
                if not units:
                    raise ValueError("文档没有可处理的文本")
                if task["kind"] == "discovery":
                    parsed[doc] = nlp.prepare(units, entries)
                    if file["status"] != "complete":
                        sources[doc] = units
                else:
                    version = config.get("rules_version", "v1")
                    open_version = config.get("open_ie_version", "1")
                    if (
                        version != "v1"
                        and (open_version in ("2", "3") or "表格属性" in config["relations"])
                        and any(u.code.startswith("T") for u in units)
                    ):
                        # The immutable text index predates merge metadata. Use
                        # the pinned original, never a newer corpus version.
                        with database() as con:
                            original = con.execute(
                                "SELECT name,content FROM document_sources WHERE id=?",
                                (doc,),
                            ).fetchone()
                        parsed_units = read_units(*original)
                        layout = {
                            (u.code, u.text): u
                            for u in parsed_units
                            if u.code.startswith("T")
                        }
                        units = [layout.get((u.code, u.text), u) for u in units]
                    graph = nlp.graph(
                        doc,
                        units,
                        records if config.get("use_lexicon", True) else [],
                        config["relations"],
                        config.get("entity_types"),
                        rules_version=version,
                        open_ie_version=open_version,
                        corpus_version=file["corpus_version"],
                        extraction_mode=config.get("extraction_mode", "rules"),
                        ontology=config.get("ontology"),
                    )
                    with database(True) as con:
                        if not owns(con, key, owner):
                            return
                        store_units(con, doc, units)
                        con.execute(
                            "UPDATE task_docs SET status='complete',graph=? WHERE task=? AND document=?",
                            (pack(graph), key, doc),
                        )
            except Exception as exc:
                if file["status"] != "complete":
                    failed(doc, exc)
                else:
                    raise
        if sources:
            ranked = nlp.rank_batch(parsed, records, config["algorithm"], suppressed)
            for doc, units in sources.items():
                try:
                    hits = ranked[doc]
                    if task["mode"] == "assisted":
                        nlp.add_model_results(
                            hits, units, records, config, parsed[doc], suppressed
                        )
                    with database(True) as con:
                        if not owns(con, key, owner):
                            return
                        store_units(con, doc, units)
                        domain = semantic.domain_of(con, task["library"])
                        types = semantic.all_types(con, domain)
                        for (code, a, b), (
                            word,
                            lang,
                            score,
                            method,
                            advice,
                        ) in hits.items():
                            if refs := codes.get(word.casefold()):
                                advice["standards"] = [
                                    dict(
                                        source=label,
                                        code=code,
                                        preferred=preferred,
                                        edition=edition,
                                    )
                                    for label, code, preferred, edition in refs
                                ]
                            item = semantic.suggest(
                                con, domain, types, advice.get("type"), "AI 发现"
                            )
                            if item and item["status"] in semantic.USABLE:
                                advice["type_id"] = item["id"]
                            save_candidate(
                                con,
                                key,
                                task["library"],
                                doc,
                                code,
                                a,
                                b,
                                word,
                                lang,
                                score,
                                method,
                                advice,
                            )
                        con.execute(
                            "UPDATE task_docs SET status='complete',error=NULL WHERE task=? AND document=?",
                            (key, doc),
                        )
                except Exception as exc:
                    failed(doc, exc)
    except Exception as exc:
        log.exception("Task %s failed", key)
        with database(True) as con:
            if owns(con, key, owner):
                con.execute(
                    "UPDATE task_docs SET status='failed',error=? WHERE task=? AND status!='complete'",
                    (problem(exc), key),
                )
    with database(True) as con:
        if owns(con, key, owner):
            error = con.execute(
                "SELECT error FROM task_docs WHERE task=? AND status='failed' LIMIT 1",
                (key,),
            ).fetchone()
            con.execute(
                "UPDATE tasks SET status=?,finished=?,error=?,owner=NULL,lease=0 WHERE id=?",
                (
                    "failed" if error else "complete",
                    now(),
                    error[0] if error else None,
                    key,
                ),
            )


async def serve(stop):
    owner = uuid4().hex
    while not stop.is_set():
        try:
            task = await asyncio.to_thread(claim, owner)
            if task:
                work = asyncio.create_task(asyncio.to_thread(run, task, owner))
                while not work.done():
                    await asyncio.wait({work}, timeout=15)
                    if not work.done():
                        with database(True) as con:
                            con.execute(
                                "UPDATE tasks SET lease=? WHERE id=? AND owner=?",
                                (time.time() + 90, task["id"], owner),
                            )
                await work
                continue
        except Exception:
            log.exception("Worker tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.6)
        except asyncio.TimeoutError:
            pass
