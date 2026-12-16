import asyncio
import io
import json
import os
import sqlite3
from importlib import metadata
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image
from pydantic import BaseModel, Field

from .ai_review import judge_candidate
from .definitions import definition_origin, suggest_definition
from .documents import PATENT_FIGURE, digest
from .models import model_config
from .nlp import exact_writing, surfaces, writings
from .relations import RULES, VERSION as GRAPH_VERSION
from .store import (
    candidate_source,
    database,
    effective_concepts,
    evidence_image_data,
    initialize,
    now,
    pack,
    review_catalog_state,
    snapshot,
    uid,
)
from .graph_snapshot import graph_snapshot
from .worker import serve
from . import semantic as sem
from . import (
    corpus,
    lifecycle,
    vocabulary,
    vocabulary_api,
    standards,
    predicates,
    ontology,
    open_relations,
    facts,
    modeling,
    impact,
)
from .lifecycle import Review, apply_review
from .type_api import router as type_router


@asynccontextmanager
async def lifespan(app):
    initialize()
    references = os.getenv("WORKBENCH_INSTALL_REFERENCES")
    if references == "1" or (references is None and not os.getenv("WORKBENCH_DB")):
        await asyncio.to_thread(standards.install_references, once=references is None)
    stop = asyncio.Event()
    worker = asyncio.create_task(serve(stop))
    try:
        yield
    finally:
        stop.set()
        await worker


app = FastAPI(title="术语工作台", version="1.0", lifespan=lifespan)
app.include_router(type_router)
app.include_router(corpus.router)
app.include_router(lifecycle.router)
app.include_router(standards.router)
app.include_router(vocabulary_api.router)
app.include_router(predicates.router)
app.include_router(ontology.router)
app.include_router(facts.router)
app.include_router(modeling.router)
app.include_router(impact.router)


@app.exception_handler(KeyError)
async def missing(_, exc):
    return JSONResponse({"detail": str(exc.args[0])}, status_code=404)


@app.exception_handler(sqlite3.IntegrityError)
async def duplicate(_, exc):
    return JSONResponse({"detail": "记录重复或引用的记录不存在"}, status_code=409)


def required(con, table, key):
    row = con.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
    if not row:
        raise KeyError("记录不存在")
    return row


def cleaned(value, label="名称"):
    value = value.strip()
    if not value:
        raise HTTPException(422, label + "不能为空")
    return value


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class Member(Name):
    role: str = Field(min_length=1, max_length=80)


class FormEdit(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    language: str = Field(min_length=1, max_length=40)
    type: str = Field(min_length=1, max_length=80)


class ConceptEdit(Name):
    en: str = Field(default="", max_length=400)
    definition: str = Field(min_length=1, max_length=3000)
    definition_suggestion: str | None = None
    type: str = Field(min_length=1, max_length=100)
    forms: list[FormEdit] = Field(default_factory=list)
    original: dict | None = None


class RetrySelection(BaseModel):
    documents: list[str]


class DefinitionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    semantic_type: str = Field(default="", max_length=100)
    candidate: str | None = None
    context: str = Field(default="", max_length=6000)


def window(total, page, size):
    current = min(page, max(1, (total + size - 1) // size))
    return {"total": total, "page": current, "page_size": size}, (current - 1) * size


def page_of(items, page, size):
    data, start = window(len(items), page, size)
    return dict(data, items=items[start : start + size])


Page = Query(1, ge=1)
Size = Query(5, ge=1, le=100)


@app.get("/api/health")
def health():
    return {"status": "ok", "models": model_config(), "relations": list(RULES)}


@app.get("/api/catalog")
def catalog():
    with database() as con:
        result = {}
        for table in ("domains", "libraries", "tenants", "teams", "members"):
            result[table] = [
                dict(r) for r in con.execute(f"SELECT * FROM {table} ORDER BY rowid")
            ]
        return result


@app.post("/api/domains", status_code=201)
def add_domain(body: Name):
    with database(True) as con:
        id = uid("domain")
        con.execute("INSERT INTO domains VALUES(?,?)", (id, cleaned(body.name)))
        return {"id": id}


@app.post("/api/domains/{domain}/libraries", status_code=201)
def add_library(domain: str, body: Name):
    with database(True) as con:
        required(con, "domains", domain)
        id = uid("lib")
        con.execute(
            "INSERT INTO libraries VALUES(?,?,?,'v1.0.0')",
            (id, domain, cleaned(body.name)),
        )
        con.execute("INSERT INTO versions VALUES(?,'v1.0.0',?,'[]','[]')", (id, now()))
        return {"id": id}


@app.post("/api/tenants", status_code=201)
def add_tenant(body: Name):
    with database(True) as con:
        id = uid("tenant")
        con.execute("INSERT INTO tenants VALUES(?,?)", (id, cleaned(body.name)))
        return {"id": id}


@app.post("/api/tenants/{tenant}/teams", status_code=201)
def add_team(tenant: str, body: Name):
    with database(True) as con:
        required(con, "tenants", tenant)
        id = uid("team")
        con.execute("INSERT INTO teams VALUES(?,?,?)", (id, tenant, cleaned(body.name)))
        return {"id": id}


@app.post("/api/teams/{team}/members", status_code=201)
def add_member(team: str, body: Member):
    with database(True) as con:
        required(con, "teams", team)
        id = uid("user")
        con.execute(
            "INSERT INTO members VALUES(?,?,?,?)",
            (id, team, cleaned(body.name), cleaned(body.role)),
        )
        return {"id": id}


@app.get("/api/libraries/{lib}/concepts")
def concepts(
    lib: str,
    q: str = "",
    version: str = "",
    working: bool = False,
    language: str = "",
    exact: bool = False,
    ontology_linked: bool = False,
    page: int = Page,
    page_size: int = Size,
):
    with database() as con:
        version = version or required(con, "libraries", lib)["version"]
        if working:
            current, drafts = review_catalog_state(con, lib)
            if version != current:
                raise HTTPException(409, "仅当前版本可以叠加草稿")
            records = [
                dict(item, draft=key in drafts)
                for key, item in effective_concepts(con, lib, current, drafts).items()
            ]
        else:
            records = snapshot(con, lib, version)
        graph_types = sem.task_types(con, lib)
        term = q.strip().casefold()
        lang = {"zh": "中文", "en": "英文", "und": "语言无关"}.get(language, language)

        def matches(record):
            values = [
                word for word, label in writings(record) if not lang or label == lang
            ]
            if not lang:
                values.append(record["id"])
            if exact and term:
                return any(exact_writing(q.strip(), v) for v in values)
            return any(term in v.casefold() for v in values)

        items = [r for r in records if matches(r)]
        if ontology_linked:
            _, _, bindings = ontology.published(con, sem.domain_of(con, lib))
            items = [
                r
                for r in items
                if bindings.get((lib, r["id"]), {}).get("link", "none") != "none"
            ]
        return dict(
            page_of(items, page, page_size),
            version=version,
            concept_count=len(records),
            semantic_types=sorted(
                {
                    t["name"] if (t := sem.concept_type(graph_types, r)) else r["type"]
                    for r in records
                }
            ),
            form_count=sum(len(set(surfaces(r))) for r in records),
        )


@app.get("/api/libraries/{lib}/versions")
def versions(lib: str):
    with database() as con:
        library = required(con, "libraries", lib)
        items = [
            {
                "version": r["version"],
                "created": r["created"],
                "changed": json.loads(r["changes"]),
                "count": len(json.loads(r["snapshot"])),
            }
            for r in con.execute(
                "SELECT * FROM versions WHERE library=? ORDER BY rowid DESC", (lib,)
            )
        ]
        drafts = [
            json.loads(r[0])
            for r in con.execute(
                "SELECT payload FROM drafts WHERE library=? ORDER BY rowid", (lib,)
            )
        ]
        return {"current": library["version"], "items": items, "draft": drafts}


@app.get("/api/libraries/{lib}/concepts/{concept_id}")
def concept_detail(lib: str, concept_id: str, version: str = ""):
    with database() as con:
        pinned = version or required(con, "libraries", lib)["version"]
        for record in snapshot(con, lib, pinned):
            if record["id"] == concept_id:
                return record
        raise KeyError("该版本中没有这个概念")


@app.get("/api/libraries/{lib}/concepts/{concept_id}/form")
def form_detail(lib: str, concept_id: str, writing: str, version: str = ""):
    with database() as con:
        version = version or required(con, "libraries", lib)["version"]
        for concept in snapshot(con, lib, version):
            if concept["id"] == concept_id:
                for form in concept["forms"]:
                    if form["text"] == writing:
                        return {
                            "version": version,
                            "concept": {
                                k: concept[k]
                                for k in ("id", "name", "definition", "type")
                            },
                            "form": form,
                        }
        raise KeyError("该词库版本的概念中没有这条写法")


@app.post("/api/libraries/{lib}/definition-suggestions")
def generate_definition(lib: str, body: DefinitionRequest):
    return suggest_definition(
        lib,
        cleaned(body.name),
        body.semantic_type.strip(),
        body.candidate,
        body.context,
    )


def draft_record(con, lib, version, cid):
    row = con.execute(
        "SELECT payload FROM drafts WHERE library=? AND concept=?", (lib, cid)
    ).fetchone()
    if row:
        return json.loads(row[0])
    for record in snapshot(con, lib, version):
        if record["id"] == cid:
            return record
    raise KeyError("概念不存在")


def edit_draft(lib, body, cid=None):
    with database(True) as con:
        version = required(con, "libraries", lib)["version"]
        old = {}
        if cid:
            old = draft_record(con, lib, version, cid)
            if body.original is not None and body.original != old:
                raise HTTPException(409, "该概念已有新的草稿，请刷新后重新编辑")
        cid = cid or uid("C")
        previous = {f["text"]: f for f in old.get("forms", [])}
        forms = []
        for f in body.forms:
            text = cleaned(f.text)
            if text in {i["text"] for i in forms}:
                raise HTTPException(422, "同一概念下的写法重复")
            forms.append(
                dict(
                    text=text,
                    type=cleaned(f.type),
                    language=cleaned(f.language),
                    evidence=previous.get(text, {}).get("evidence", []),
                )
            )
            prior = previous.get(text)
            if (
                prior
                and prior.get("derived")
                and all(prior[k] == forms[-1][k] for k in ("language", "type"))
            ):
                forms[-1]["derived"] = True
        record = dict(
            old,
            id=cid,
            name=cleaned(body.name),
            en=body.en.strip(),
            type=cleaned(body.type),
            definition=cleaned(body.definition, "定义"),
            forms=forms,
        )
        record.pop("derived_from", None)
        lifecycle.validate_edit(con, lib, record)
        sem.bind_type(con, lib, record, old)
        if body.definition_suggestion:
            record["definition_origin"] = definition_origin(
                con, body.definition_suggestion, lib, record["name"], record["type"]
            )
        elif any(old.get(k) != record[k] for k in ("definition", "name", "type")):
            record.pop("definition_origin", None)
        con.execute(
            "INSERT OR REPLACE INTO drafts VALUES(?,?,?)", (lib, cid, pack(record))
        )
        return record


@app.post("/api/libraries/{lib}/drafts", status_code=201)
def create_concept(lib: str, body: ConceptEdit):
    return edit_draft(lib, body)


@app.put("/api/libraries/{lib}/drafts/{concept_id}")
def update_concept(lib: str, concept_id: str, body: ConceptEdit):
    return edit_draft(lib, body, concept_id)


@app.post("/api/libraries/{lib}/drafts/{concept_id}/evidence")
def add_evidence(
    lib: str,
    concept_id: str,
    writing: str = Form(..., min_length=1, max_length=400),
    version: str = Form(...),
    kind: Literal["text", "image"] = Form(...),
    source: str = Form(..., min_length=1, max_length=500),
    location: str = Form(..., min_length=1, max_length=500),
    source_version: str = Form("", max_length=200),
    url: str = Form("", max_length=3000),
    excerpt: str = Form("", max_length=50000),
    occurrence: int = Form(1, ge=1),
    image: UploadFile | None = File(None),
):
    if not source.strip() or not location.strip():
        raise HTTPException(422, "请填写文献题名和具体位置")
    ev = dict(kind=kind, source=source.strip(), location=location.strip(), text=excerpt)
    if source_version.strip():
        ev["source_version"] = source_version.strip()
    if url.strip():
        try:
            target = urlsplit(url.strip())
            valid = target.scheme in {"http", "https"} and target.hostname
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(422, "出处链接需要完整的 HTTP 或 HTTPS 地址")
        ev["url"] = url.strip()
    if kind == "text":
        # Select the requested non-overlapping occurrence, in Python Unicode offsets.
        pieces = excerpt.split(writing, occurrence)
        if len(pieces) <= occurrence:
            raise HTTPException(422, "原文摘录中没有指定的写法或出现位置")
        start = len(writing.join(pieces[:occurrence]))
        ev.update(start=start, end=start + len(writing))
    else:
        if not image:
            raise HTTPException(422, "请选择原图")
        raw = image.file.read()
        try:
            with Image.open(
                io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")
            ) as uploaded:
                media_type = Image.MIME[uploaded.format]
                uploaded.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "请选择可读取的 PNG、JPEG 或 WebP 图片") from exc
        sha = digest(raw)
        ev.update(
            image=f"/api/libraries/{lib}/images/{sha}",
            digest=sha,
            text=excerpt.strip() or location.strip(),
        )
    with database(True) as con:
        if required(con, "libraries", lib)["version"] != version:
            raise HTTPException(409, "词库已有新版本，请在最新版本上补充证据")
        record = draft_record(con, lib, version, concept_id)
        form = next((f for f in record["forms"] if f["text"] == writing), None)
        if form is None:
            raise HTTPException(409, "当前草稿中没有这条写法，请重新选择")
        if ev not in form["evidence"]:
            if kind == "image":
                con.execute(
                    "INSERT OR IGNORE INTO evidence_images VALUES(?,?,?,?)",
                    (lib, sha, media_type, raw),
                )
            form["evidence"].append(ev)
            form.pop("derived", None)
            record.pop("derived_from", None)
            con.execute(
                "INSERT OR REPLACE INTO drafts VALUES(?,?,?)",
                (lib, concept_id, pack(record)),
            )
        return {"concept": concept_id, "writing": writing, "evidence": ev}


@app.get("/api/libraries/{lib}/images/{sha}")
def evidence_image(lib: str, sha: str):
    with database() as con:
        media_type, content = evidence_image_data(con, lib, sha)
        return Response(
            content,
            media_type=media_type,
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )


@app.get("/api/libraries/{lib}/diff")
def compare(lib: str, base: str, target: str):
    with database() as con:
        previous = {r["id"]: r for r in snapshot(con, lib, base)}
        current = {r["id"]: r for r in snapshot(con, lib, target)}
        return [
            {"id": key, "before": previous.get(key), "after": current.get(key)}
            for key in sorted(previous.keys() | current.keys())
            if previous.get(key) != current.get(key)
        ]


@app.get("/api/libraries/{lib}/versions/{version}/export")
def export(lib: str, version: str):
    with database() as con:
        items = snapshot(con, lib, version)
    return Response(
        "".join(pack(dict(r, library=lib, version=version)) + "\n" for r in items),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{lib}-{version}.jsonl"'
        },
    )


@app.get("/api/libraries/{lib}/documents")
def documents(lib: str):
    with database() as con:
        required(con, "libraries", lib)
        return [
            dict(r)
            for r in con.execute(
                """SELECT id,name,digest,length(content) AS size,corpus_version,number,asset,archived
                FROM document_sources WHERE library=? ORDER BY name""",
                (lib,),
            )
        ]


@app.get("/api/libraries/{lib}/documents/{doc}/source")
def source_document(lib: str, doc: str):
    with database() as con:
        row = con.execute(
            "SELECT name,content FROM document_sources WHERE id=? AND library=?",
            (doc, lib),
        ).fetchone()
        if not row:
            raise KeyError("原文档不存在")
        filename = quote(row["name"], safe="")
        return Response(
            row["content"],
            media_type="application/octet-stream",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + filename},
        )


TASK_SELECT = """SELECT t.id,t.kind,t.library,t.version,t.name,t.status,t.mode,t.created,t.finished,t.error,t.config,
    (SELECT source FROM task_reuse WHERE task=t.id) AS reused_from,
    (SELECT COUNT(*) FROM task_docs WHERE task=t.id) AS file_count,
    (SELECT COUNT(*) FROM task_docs WHERE task=t.id AND status='complete') AS completed,
    (SELECT COUNT(*) FROM task_candidates WHERE task=t.id) AS candidate_count FROM tasks t"""


def task_row(row):
    data = dict(row)
    data["status"] = (
        data["status"]
        .removesuffix("_v2")
        .removesuffix("_graph")
        .removesuffix("_open")
        .removesuffix("_ontology")
        .removesuffix("_ie2")
        .removesuffix("_ie3")
    )
    data["config"] = json.loads(data["config"])
    data["config"].pop("type_catalog", None)
    data["config"].pop("ontology", None)
    return data


@app.get("/api/libraries/{lib}/tasks")
def tasks(
    lib: str,
    kind: Literal["discovery", "graph"] = "discovery",
    q: str = "",
    status: str = "",
    page: int = Page,
    page_size: int = Size,
):
    where = " WHERE t.library=? AND t.kind=? AND (?='' OR t.status IN (?,?,?,?,?,?,?)) AND instr(lower(t.id||' '||t.name),lower(?))>0"
    args = (
        lib,
        kind,
        status,
        status,
        status + "_v2",
        status + "_graph",
        status + "_open",
        status + "_ontology",
        status + "_ie2",
        status + "_ie3",
        q.strip(),
    )
    with database() as con:
        required(con, "libraries", lib)
        total = con.execute("SELECT count(*) FROM tasks t" + where, args).fetchone()[0]
        result, offset = window(total, page, page_size)
        rows = con.execute(
            TASK_SELECT + where + " ORDER BY t.seq DESC LIMIT ? OFFSET ?",
            (*args, page_size, offset),
        )
        return dict(result, items=[task_row(r) for r in rows])


def queue_status(config):
    if config.get("open_ie_version") == "3":
        return "queued_ie3"
    if config.get("open_ie_version") == "2":
        return "queued_ie2"
    if "use_bindings" in config:
        return "queued_ontology"
    if "extraction_mode" in config:
        return "queued_open"
    if config.get("rules_version") == GRAPH_VERSION:
        return "queued_graph"
    return "queued_v2" if "lexicons" in config else "queued"


@app.post("/api/libraries/{lib}/tasks", status_code=202)
def create_task(
    lib: str,
    name: str = Form(..., max_length=160),
    kind: Literal["discovery", "graph"] = Form("discovery"),
    version: str = Form(""),
    mode: Literal["local", "assisted"] = Form("local"),
    algorithm: Literal["cvalues", "combo_basic"] = Form("cvalues"),
    relations: list[str] = Form(default=[]),
    extraction_mode: Literal["rules", "open", "hybrid", "ontology"] = Form("rules"),
    use_lexicon: bool = Form(True),
    use_bindings: bool = Form(True),
    map_predicates: bool = Form(True),
    entity_types: list[str] = Form(default=[]),
    documents: list[str] = Form(default=[]),
    files: list[UploadFile] = File(default=[]),
):
    name = cleaned(name)
    if not documents and not files:
        raise HTTPException(422, "请选择语料或上传 TXT、DOCX 文档")
    if kind == "graph" and (mode != "local" or any(p not in RULES for p in relations)):
        raise HTTPException(422, "图谱任务需要有效的关系配置")
    if (
        kind == "graph"
        and extraction_mode in ("open", "ontology")
        and set(relations) - {"表格属性"}
    ):
        raise HTTPException(422, "此抽取方式仅可额外选用表格属性")
    uploads = [corpus.read_file(file) for file in files]
    config = (
        {"algorithm": algorithm}
        if kind == "discovery"
        else {
            "rules_version": GRAPH_VERSION,
            "relations": sorted(
                set(
                    relations
                    if extraction_mode in ("open", "ontology")
                    else relations or RULES
                )
            ),
            "extraction_mode": extraction_mode,
            "use_lexicon": use_lexicon,
            "use_bindings": use_lexicon and use_bindings,
            "map_predicates": map_predicates,
            "open_ie_version": open_relations.VERSION,
            "entity_types": sorted(set(entity_types)),
        }
    )
    config["pipeline_version"] = (
        vocabulary.PIPELINE_VERSION if kind == "discovery" else "6"
    )
    components = ["spacy", "en_core_web_sm", "zh_core_web_sm"]
    if kind == "discovery":
        components.extend(["textacy", "pyate", "jieba"])
    elif extraction_mode in ("open", "hybrid"):
        components.append("jieba")
    config["components"] = {}
    for component in components:
        try:
            config["components"][component] = metadata.version(component)
        except metadata.PackageNotFoundError:
            config["components"][component] = "unavailable"
    if mode == "assisted":
        config.update(model_config())
    with database(True) as con:
        library = required(con, "libraries", lib)
        pinned = library["version"] if version in ("", "latest") else version
        records = snapshot(con, lib, pinned)
        if kind == "graph":
            domain = library["domain"]
            model = ontology.pin(
                con, domain, lib, records, map_predicates, config["use_bindings"]
            )
            if extraction_mode == "ontology" and not model["predicates"]:
                raise HTTPException(422, "本体引导需要启用至少一个已发布的领域谓词")
            config.update(
                domain=domain,
                ontology=model,
                ontology_version=model["version"],
                binding_version=model["binding_version"],
                class_revision=model["class_revision"],
                predicate_count=len(model["predicates"]),
                binding_count=len(model["bindings"]),
            )
        if kind == "discovery":
            config["lexicons"] = vocabulary.pin(con, library["domain"], lib)
        if mode == "assisted" or kind == "graph":
            config["type_catalog"] = sem.task_types(con, lib)
        selected = {}
        for doc in documents:
            local, filename = corpus.bind(con, lib, library["domain"], doc)
            selected[local] = filename
        for fname, content in uploads:
            item = corpus.ingest(
                con, library["domain"], fname, content, task_upload=True
            )
            local, filename = corpus.bind(
                con, lib, library["domain"], item["id"], allow_error=True
            )
            selected[local] = fname
        seq = con.execute(
            """INSERT INTO tasks(kind,library,version,name,mode,config,status,created)
            VALUES(?,?,?,?,?,?,?,?)""",
            (
                kind,
                lib,
                pinned,
                name,
                mode,
                pack(config),
                queue_status(config),
                now(),
            ),
        ).lastrowid
        key = f"{'D' if kind == 'discovery' else 'T'}-{seq:03}"
        con.execute("UPDATE tasks SET id=? WHERE seq=?", (key, seq))
        con.executemany(
            "INSERT INTO task_docs VALUES(?,?,?,'queued',NULL,NULL)",
            [(key, d, n) for d, n in selected.items()],
        )
        return {"id": key, "version": pinned, "status": "queued"}


@app.get("/api/tasks/{task}")
def detail(task: str):
    with database() as con:
        r = con.execute(TASK_SELECT + " WHERE t.id=?", (task,)).fetchone()
        if not r:
            raise KeyError("任务不存在")
        docs = [
            dict(d)
            for d in con.execute(
                """SELECT td.document AS id,td.name,td.status,td.error,d.digest,d.asset,d.domain,d.corpus_version,d.number
            FROM task_docs td JOIN document_sources d ON d.id=td.document WHERE td.task=? ORDER BY td.rowid""",
                (task,),
            )
        ]
        return dict(task_row(r), documents=docs)


@app.post("/api/tasks/{task}/retry", status_code=202)
def retry(task: str, selection: RetrySelection | None = None):
    with database(True) as con:
        t = required(con, "tasks", task)
        if t["status"] != "failed":
            raise HTTPException(409, "仅失败任务可续跑")
        failed = {
            r[0]
            for r in con.execute(
                "SELECT document FROM task_docs WHERE task=? AND status='failed'",
                (task,),
            )
        }
        selected = set(selection.documents) if selection is not None else failed
        if not selected or not selected.issubset(failed):
            raise HTTPException(422, "请选择该任务中失败的文档")
        con.executemany(
            "UPDATE task_docs SET status='queued',error=NULL WHERE task=? AND document=?",
            ((task, d) for d in selected),
        )
        con.execute(
            "UPDATE tasks SET status=?,error=NULL,finished=NULL,owner=NULL WHERE id=?",
            (queue_status(json.loads(t["config"])), task),
        )
        return {"id": task, "version": t["version"]}


CANDIDATE_JOIN = """ FROM candidates c JOIN task_candidates tc ON tc.candidate=c.id
    JOIN tasks t ON t.id=tc.task JOIN units u ON u.document=c.document AND u.code=c.code
    JOIN task_docs d ON d.task=t.id AND d.document=c.document"""
CANDIDATE_FIELDS = """c.*,t.id AS task,d.name AS source,u.text,u.location,tc.score,tc.method,tc.advice,
    (SELECT payload FROM candidate_ai_reviews WHERE candidate=c.id) AS ai_review"""


@app.get("/api/libraries/{lib}/candidates")
def candidates(
    lib: str,
    candidate: str = "",
    concept: str = "",
    task: str = "",
    q: str = "",
    status: str = "",
    page: int = Page,
    page_size: int = Size,
):
    clauses = ["c.library=?"]
    args = [lib]
    if task:
        clauses.append("t.id=?")
        args.append(task)
    else:
        clauses.append(
            "t.seq=(SELECT MAX(t2.seq) FROM task_candidates tc2 JOIN tasks t2 ON t2.id=tc2.task WHERE tc2.candidate=c.id)"
        )
    if candidate:
        clauses.append("c.id=?")
        args.append(candidate)
    if concept:
        clauses.append(
            "(c.concept=? OR EXISTS(SELECT 1 FROM candidate_corrections x WHERE x.candidate=c.id AND x.concept=?))"
        )
        args.extend([concept, concept])
    if status == "correction":
        clauses.append(
            "EXISTS(SELECT 1 FROM candidate_corrections x WHERE x.candidate=c.id)"
        )
    elif status:
        clauses.append("c.status=?")
        args.append(status)
    if q.strip():
        clauses.append("instr(lower(c.term),lower(?))>0")
        args.append(q.strip())
    where = CANDIDATE_JOIN + " WHERE " + " AND ".join(clauses)
    with database() as con:
        work = lifecycle.Workspace(con, lib)
        counts = dict(
            con.execute(
                """SELECT c.status, count(*) FROM candidates c WHERE c.library=?
            AND (?='' OR EXISTS(SELECT 1 FROM task_candidates z WHERE z.candidate=c.id AND z.task=?))
            GROUP BY c.status""",
                (lib, task, task),
            )
        )
        counts["correction"] = con.execute(
            """SELECT count(*) FROM candidate_corrections x JOIN candidates c ON c.id=x.candidate
            WHERE c.library=? AND (?='' OR EXISTS(SELECT 1 FROM task_candidates z WHERE z.candidate=c.id AND z.task=?))""",
            (lib, task, task),
        ).fetchone()[0]
        total, pending = con.execute(
            "SELECT COUNT(*),COUNT(CASE WHEN c.status='pending' THEN 1 END)" + where,
            args,
        ).fetchone()
        result, start = window(total, page, page_size)
        types = sem.all_types(con, sem.domain_of(con, lib))
        rows = con.execute(
            "SELECT "
            + CANDIDATE_FIELDS
            + where
            + " ORDER BY tc.score DESC,c.id LIMIT ? OFFSET ?",
            (*args, page_size, start),
        )
        return dict(
            result,
            pending=pending,
            counts=counts,
            items=[
                dict(
                    dict(r),
                    **lifecycle.candidate_info(work, r),
                    advice=json.loads(r["advice"]),
                    type_context=sem.candidate_types(con, r["id"], types, task),
                    ai_review=json.loads(r["ai_review"]) if r["ai_review"] else None,
                )
                for r in rows
            ],
        )


@app.post("/api/libraries/{lib}/candidates/{candidate}/review")
def review(lib: str, candidate: str, body: Review):
    with database(True) as con:
        row = candidate_source(con, lib, candidate)
        return apply_review(con, row, body)


def completed_ai_review(con, row):
    if row["status"] == "pending":
        return None
    last = con.execute(
        """SELECT source FROM candidate_events WHERE candidate=? AND source!='publish'
          ORDER BY seq DESC LIMIT 1""",
        (row["id"],),
    ).fetchone()
    if last and last[0] != "ai":
        raise HTTPException(409, "该候选已由人工处理，请刷新队列")
    saved = con.execute(
        "SELECT payload FROM candidate_ai_reviews WHERE candidate=?", (row["id"],)
    ).fetchone()
    if saved:
        report = json.loads(saved[0])
        status_matches = (
            row["status"] == "hold"
            if report["action"] == "hold"
            else row["status"] in ("draft", "published")
        )
        if status_matches and report["concept"] == row["concept"]:
            return {
                "id": row["id"],
                "status": row["status"],
                "concept": row["concept"],
                "ai_review": report,
            }
    raise HTTPException(409, "该候选已由人工处理，请刷新队列")


@app.post("/api/libraries/{lib}/candidates/{candidate}/ai-review")
def ai_review(lib: str, candidate: str, task: str = "", revision: int | None = None):
    # Re-evaluate once if another reviewer changes this library while the model is running.
    expected = revision
    for _ in range(2):
        with database() as con:
            row = dict(candidate_source(con, lib, candidate))
            if expected is None:
                expected = lifecycle.revision(con, candidate)
            elif expected != lifecycle.revision(con, candidate):
                raise HTTPException(409, "候选已被处理，请刷新队列")
            domain = sem.domain_of(con, lib)
            types = sem.all_types(con, domain)
            rev = sem.revision(con, domain)
            row["type_context"] = sem.candidate_types(con, candidate, types, task)
            previous = completed_ai_review(con, row)
            if previous:
                return previous
            version, drafts = review_catalog_state(con, lib)
            records = effective_concepts(con, lib, version, drafts)
            sem.annotate(records.values(), types)
        report = judge_candidate(row, lib, version, records, drafts)
        with database(True) as con:
            current = candidate_source(con, lib, candidate)
            previous = completed_ai_review(con, current)
            if previous:
                return previous
            if expected != lifecycle.revision(con, candidate):
                raise HTTPException(409, "候选已被处理，请刷新队列")
            if (version, drafts) != review_catalog_state(con, lib):
                continue
            if rev != sem.revision(con, domain) or row[
                "type_context"
            ] != sem.candidate_types(con, candidate, types, task):
                continue
            selected = row["type_context"]["selected"]
            if report.get("suggested_type_id"):
                selected = sem.summary(types[report["suggested_type_id"]], types)
                row["type_context"].update(selected=selected, selection_basis="Decider")
            report["type_context"] = row["type_context"]
            report["type_revision"] = rev
            result = apply_review(
                con,
                current,
                Review(
                    action=report["action"],
                    concept_id=report["concept"] or "",
                    semantic_type=selected["name"] if selected else sem.DEFAULT,
                ),
                report=report,
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_ai_reviews VALUES(?,?)",
                (candidate, pack(report)),
            )
            return {**result, "ai_review": report}
    raise HTTPException(409, "审校期间词库连续更新，请使用最新词库重试")


@app.get("/api/tasks/{task}/graph")
def get_graph(
    task: str,
    download: bool = False,
    document: str = "",
    concept: str = "",
    predicate: str = "",
    mapping_status: Literal["", "mapped", "unmapped", "needs_review"] = "",
    extraction_method: Literal["", "rule", "open_ie", "table", "ontology"] = "",
):
    with database() as con:
        data = graph_snapshot(
            con, task, document, concept, predicate, mapping_status, extraction_method
        )
    return JSONResponse(
        data,
        headers={"Content-Disposition": f'attachment; filename="{task}.json"'}
        if download
        else {},
    )


@app.get("/api/tasks/{task}/relations/{document}/{relation}")
def relation_detail(task: str, document: str, relation: str):
    with database() as con:
        row = con.execute(
            "SELECT graph FROM task_docs WHERE task=? AND document=? AND status='complete'",
            (task, document),
        ).fetchone()
        if row and row[0]:
            g = json.loads(row[0])
            for r in g["relations"]:
                if r["id"] == document + "/" + relation:
                    return {
                        "relation": r,
                        "nodes": [
                            n
                            for n in g["nodes"]
                            if n["id"] in (r["subject"], r["object"])
                        ],
                        "mentions": [
                            m
                            for m in g["mentions"]
                            if m["id"]
                            in (r.get("subject_mention"), r.get("object_mention"))
                        ],
                        "evidence": [
                            g["evidence"][k]
                            for k in [r["evidence"], *r.get("context", [])]
                        ],
                    }
        raise KeyError("关系记录不存在")


@app.get("/api/assets/{asset}")
def asset_file(asset: str):
    if asset == "patent-figure":
        return FileResponse(PATENT_FIGURE)
    with database() as con:
        source = con.execute(
            "SELECT content FROM lexicon_sources WHERE asset=?", (asset,)
        ).fetchone()
    if not source:
        raise KeyError("资源不存在")
    return Response(source["content"], media_type="text/plain")
