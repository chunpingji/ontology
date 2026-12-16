"""P1 packages are local experiment outputs. Only an explicit expert action imports a batch."""

import json
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, StrictInt, StrictStr

from .documents import ROOT
from .fact_sources import (
    Document,
    Statement,
    StrictInput,
    fingerprint,
    source_documents,
    units,
    validate_statement,
)
from .graph_snapshot import graph_snapshot
from .store import now, pack
from .type_api import check

OUTPUTS = ROOT / "outputs"


class Metadata(StrictInput):
    source: StrictStr
    corpus_version: StrictStr
    digest: StrictStr
    graph: StrictStr
    task: StrictStr | None = None
    version: StrictStr
    identity: StrictStr
    qwen_model: StrictStr
    decider_model: StrictStr
    results_sha256: StrictStr


class Proposal(StrictInput):
    id: StrictStr
    document: StrictStr
    corpus_version: StrictStr
    unit: StrictStr
    evidence: StrictStr
    segment: StrictStr
    method: StrictStr
    subject: dict
    object: dict
    predicate: StrictStr
    predicate_start: StrictInt
    predicate_end: StrictInt
    polarity: StrictStr
    modality: StrictStr
    qualifiers: list[dict]
    conditions: list[dict]
    kind: Literal["novel"]
    decision: Literal["accept"]


class Package(StrictInput):
    format_id: Literal["p1-review-v1"] = Field(alias="schema")
    metadata: Metadata
    rows: list[Proposal] = Field(min_items=1, max_items=5000)


def packages(con, domain, task):
    check(task.strip(), "请指定图谱任务")
    sources = {r["document"]: r for r in source_documents(con, domain, task)}
    check(sources, "未找到该领域的已完成图谱文档", 404)
    exported = None
    seen = set()
    for path in sorted(OUTPUTS.glob("*/p1-review.json")):
        if (
            not path.resolve().is_relative_to(OUTPUTS.resolve())
            or path.stat().st_size > 16_000_000
        ):
            continue
        try:
            data = Package.parse_raw(path.read_bytes())
            meta = data.metadata
            row = sources.get(meta.source)
            if not row or meta.task and meta.task != task:
                continue
            if (
                not meta.corpus_version
                or meta.corpus_version != row["corpus_version"]
                or meta.digest != row["digest"]
            ):
                continue
            doc = Document(row, units(con, meta.source, meta.corpus_version))
            if meta.task:
                documents = {
                    meta.source: {
                        "name": row["original_name"],
                        "digest": row["digest"],
                        "corpus_version": row["corpus_version"],
                    }
                }
                graph = fingerprint(dict(doc.graph, documents=documents))
            else:
                if not exported:
                    exported = fingerprint(graph_snapshot(con, task))
                graph = exported
            if meta.graph != graph:
                continue
            ids = set()
            rows = []
            for proposal in data.rows:
                r = proposal.dict()
                check(
                    proposal.document == meta.source
                    and proposal.corpus_version == meta.corpus_version
                    and proposal.id.startswith(doc.prefix)
                    and proposal.id not in ids
                    and proposal.evidence == doc.prefix + proposal.unit
                    and proposal.unit in doc.originals,
                    "P1 来源不匹配或编号重复",
                )
                ids.add(proposal.id)
                item = doc.extract(r, "p1")
                value = Statement.parse_obj(item["statement"]).dict()
                validate_statement(value, item["quotes"])
                rows.append(r)
            batch = fingerprint([task, meta.dict(), rows])
            if batch not in seen:
                seen.add(batch)
                yield {
                    "batch": batch,
                    "metadata": meta.dict(),
                    "rows": rows,
                    "task": task,
                }
        except (ValueError, HTTPException, OSError, TypeError, KeyError):
            # A broken or unrelated package must never partially enter the queue.
            continue


def preview(con, domain, task):
    result = []
    for item in packages(con, domain, task):
        existing = con.execute(
            "SELECT actor,created FROM fact_imports WHERE batch=?", (item["batch"],)
        ).fetchone()
        item["imported"] = dict(existing) if existing else None
        result.append(item)
    return result


def authorize(con, domain, task, batch, actor):
    existing = con.execute(
        """SELECT b.batch,b.proposals FROM fact_imports b JOIN tasks t ON t.id=b.task
        JOIN libraries l ON l.id=t.library WHERE b.batch=? AND b.task=? AND l.domain=?""",
        (batch, task, domain),
    ).fetchone()
    if existing:
        return {
            "batch": batch,
            "count": len(json.loads(existing["proposals"])),
            "created": False,
        }
    item = next((p for p in packages(con, domain, task) if p["batch"] == batch), None)
    check(item, "预览已变化或来源、候选区间不匹配，请重新预览", 409)
    con.execute(
        "INSERT INTO fact_imports VALUES(?,?,?,?,?,?,?)",
        (
            batch,
            task,
            item["metadata"]["source"],
            actor,
            now(),
            pack(item["metadata"]),
            pack(item["rows"]),
        ),
    )
    return {"batch": batch, "count": len(item["rows"]), "created": True}
