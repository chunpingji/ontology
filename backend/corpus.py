"""Immutable source versions shared within a domain. Candidate identity stays library-local."""

import json
from pathlib import Path
from urllib.parse import quote
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from zlib import error as CompressionError

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .documents import digest, read_units
from .store import (
    database,
    now,
    uid,
    effective_concepts,
    review_catalog_state,
)

router = APIRouter(prefix="/api/domains/{domain}/corpus")
VERSIONS = """SELECT v.*,d.name,length(d.content) AS size,f.title,f.archived,f.category,f.source,
    (SELECT count(*) FROM corpus_units WHERE version=v.id) AS unit_count
    FROM corpus_versions v JOIN documents d ON d.id=v.document JOIN corpus_files f ON f.id=v.asset """


def domain_exists(con, domain):
    if not con.execute("SELECT 1 FROM domains WHERE id=?", (domain,)).fetchone():
        raise KeyError("领域不存在")


def get_asset(con, domain, asset, revision=None):
    row = con.execute(
        "SELECT * FROM corpus_files WHERE domain=? AND id=?", (domain, asset)
    ).fetchone()
    if not row:
        raise KeyError("语料不存在")
    if revision is not None and row["revision"] != revision:
        raise HTTPException(409, "语料已被更新，请刷新后再操作")
    return row


def version_url(domain, asset, version):
    return f"/api/domains/{domain}/corpus/{asset}/versions/{version}/source"


def parse(name, data):
    try:
        units = read_units(name, data)
        if not units or any("\x00" in u.text for u in units):
            return [], "没有可解析的正文"
        if len({u.code for u in units}) != len(units):
            return [], "存在重复的表格坐标，请检查合并单元格"
        return units, None
    except (
        BadZipFile,
        ValueError,
        LookupError,
        CompressionError,
        ParseError,
        RuntimeError,
        OSError,
        EOFError,
    ):
        return [], "无法解析文档，请检查 DOCX 文件或 TXT 的 UTF-8 编码"


def read_file(file):
    name = Path((file.filename or "").replace("\\", "/")).name.strip()
    if Path(name).suffix.lower() not in {".txt", ".docx"}:
        raise HTTPException(422, "支持 UTF-8 TXT 和 DOCX")
    data = file.file.read()
    if not data:
        raise HTTPException(422, name + " 为空")
    return name, data


def register(
    con,
    domain,
    name,
    sha,
    document,
    *,
    asset=None,
    category="",
    source="",
    note="",
    created=None,
    error=None,
):
    ts = created or now()
    if asset:
        number = con.execute(
            "SELECT max(number)+1 FROM corpus_versions WHERE asset=?", (asset,)
        ).fetchone()[0]
        con.execute(
            "UPDATE corpus_files SET updated=?,revision=revision+1 WHERE id=?",
            (ts, asset),
        )
    else:
        asset = uid("S")
        number = 1
        con.execute(
            """INSERT INTO corpus_files(id,domain,title,category,source,updated)
                         VALUES(?,?,?,?,?,?)""",
            (asset, domain, name, category.strip(), source.strip(), ts),
        )
    key = uid("CV")
    con.execute(
        """INSERT INTO corpus_versions(id,domain,asset,number,document,digest,created,note,error)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (key, domain, asset, number, document, sha, ts, note.strip(), error),
    )
    return dict(id=key, asset=asset, number=number, duplicate=False, name=name)


def store_sections(con, version, units):
    con.executemany(
        "INSERT INTO corpus_units(version,code,location,text) VALUES(?,?,?,?)",
        ((version, u.code, u.location, u.text) for u in units),
    )


def index_originals(con):
    # Task-local units can contain coordinates from different historical parsers.
    # Keep those intact for old candidates and index each original independently.
    for v in con.execute("SELECT id, document FROM corpus_versions").fetchall():
        name, data = con.execute(
            "SELECT name,content FROM documents WHERE id=?", (v["document"],)
        ).fetchone()
        units, error = parse(name, data)
        store_sections(con, v["id"], units)
        con.execute("UPDATE corpus_versions SET error=? WHERE id=?", (error, v["id"]))


def import_existing(con):
    rows = con.execute("""SELECT d.id,d.name,d.digest,l.domain,
       (SELECT min(t.created) FROM task_docs td JOIN tasks t ON t.id=td.task WHERE td.document=d.id) AS created
       FROM documents d JOIN libraries l ON l.id=d.library ORDER BY d.rowid""").fetchall()
    for r in rows:
        if con.execute(
            "SELECT 1 FROM corpus_versions WHERE domain=? AND digest=?",
            (r["domain"], r["digest"]),
        ).fetchone():
            continue
        register(
            con,
            r["domain"],
            r["name"],
            r["digest"],
            r["id"],
            created=r["created"],
            note="从历史词库语料登记",
        )


def ingest(
    con,
    domain,
    name,
    data,
    *,
    asset=None,
    category="",
    source="",
    note="",
    task_upload=False,
):
    sha = digest(data)
    existing = con.execute(
        VERSIONS + "WHERE v.domain=? AND v.digest=?", (domain, sha)
    ).fetchone()
    if existing:
        if existing["archived"]:
            raise HTTPException(
                409, "相同内容已归档，请先恢复「" + existing["title"] + "」"
            )
        if existing["error"] and not task_upload:
            raise HTTPException(422, existing["error"])
        if asset:
            raise HTTPException(
                409,
                f"内容已存在于「{existing['title']}」v{existing['number']}，未新增版本",
            )
        return dict(
            id=existing["id"],
            asset=existing["asset"],
            number=existing["number"],
            duplicate=True,
            name=existing["title"],
        )
    units, error = parse(name, data)
    # Task uploads still use the worker's per-document failure and retry workflow.
    if error and not task_upload:
        raise HTTPException(422, name + " · " + error)
    doc = uid("F")
    con.execute(
        "INSERT INTO documents(id,library,name,digest,content) VALUES(?,NULL,?,?,?)",
        (doc, name, sha, data),
    )
    item = register(
        con,
        domain,
        name,
        sha,
        doc,
        asset=asset,
        category=category,
        source=source,
        note=note,
        error=error,
    )
    store_sections(con, item["id"], units)
    return item


def resolve_input(con, domain, key, lib=None, allow_error=False):
    # Older clients reference a library document id. A version id explicitly selects the shared source.
    if not key.startswith("CV-"):
        old = con.execute(
            "SELECT corpus_version,library FROM document_sources WHERE id=? AND domain=?",
            (key, domain),
        ).fetchone()
        if not old or (lib and lib != old["library"]):
            raise HTTPException(422, "文档不属于当前范围")
        key = old["corpus_version"]
    v = con.execute(VERSIONS + "WHERE v.domain=? AND v.id=?", (domain, key)).fetchone()
    if not v:
        raise HTTPException(422, "语料版本不属于当前领域")
    if v["archived"]:
        raise HTTPException(409, "语料已归档，请恢复后再引用")
    if v["error"] and not allow_error:
        raise HTTPException(422, v["error"])
    return v


def bind(con, lib, domain, key, allow_error=False):
    v = resolve_input(con, domain, key, lib, allow_error)
    # A document id per library preserves candidate deduplication and independent review.
    con.execute(
        """INSERT OR IGNORE INTO documents(id,library,name,digest,content)
                   VALUES(?,?,?,?,NULL)""",
        (uid("F"), lib, v["name"], v["digest"]),
    )
    doc = con.execute(
        "SELECT id FROM documents WHERE library=? AND digest=?", (lib, v["digest"])
    ).fetchone()[0]
    return doc, v["name"]


def options(con, domain):
    return [
        dict(r)
        for r in con.execute(
            VERSIONS
            + """WHERE v.domain=? AND f.archived=0 AND v.error IS NULL
        ORDER BY f.updated DESC,f.rowid DESC,v.number DESC""",
            (domain,),
        )
    ]


@router.get("")
def index(domain: str):
    with database() as con:
        domain_exists(con, domain)
        files = {
            r["id"]: dict(dict(r), versions=[])
            for r in con.execute(
                "SELECT * FROM corpus_files WHERE domain=? ORDER BY updated DESC,rowid DESC",
                (domain,),
            )
        }
        for v in con.execute(
            VERSIONS + """WHERE v.domain=? ORDER BY v.number DESC""", (domain,)
        ):
            files[v["asset"]]["versions"].append(dict(v))
        return dict(items=list(files.values()))


@router.post("", status_code=201)
def upload(
    domain: str,
    files: list[UploadFile] = File(...),
    category: str = Form("", max_length=80),
    source: str = Form("", max_length=500),
):
    loaded = [read_file(f) for f in files]
    with database(True) as con:
        domain_exists(con, domain)
        return dict(
            items=[
                ingest(con, domain, name, data, category=category, source=source)
                for name, data in loaded
            ]
        )


class Change(BaseModel):
    revision: int
    title: str = Field(min_length=1, max_length=500)
    category: str = Field(default="", max_length=80)
    source: str = Field(default="", max_length=500)
    archived: bool


@router.put("/{asset}")
def change(domain: str, asset: str, body: Change):
    if not body.title.strip():
        raise HTTPException(422, "语料标题不能为空")
    with database(True) as con:
        get_asset(con, domain, asset, body.revision)
        con.execute(
            """UPDATE corpus_files SET title=?,category=?,source=?,archived=?,updated=?,revision=revision+1
            WHERE id=? AND domain=?""",
            (
                body.title.strip(),
                body.category.strip(),
                body.source.strip(),
                body.archived,
                now(),
                asset,
                domain,
            ),
        )
        return dict(get_asset(con, domain, asset))


@router.post("/{asset}/versions", status_code=201)
def append(
    domain: str,
    asset: str,
    revision: int = Form(...),
    file: UploadFile = File(...),
    note: str = Form("", max_length=500),
):
    name, data = read_file(file)
    with database(True) as con:
        if get_asset(con, domain, asset, revision)["archived"]:
            raise HTTPException(409, "请先恢复语料")
        return ingest(con, domain, name, data, asset=asset, note=note)


def get_version(con, domain, asset, version):
    v = con.execute(
        VERSIONS + "WHERE v.domain=? AND v.asset=? AND v.id=?", (domain, asset, version)
    ).fetchone()
    if not v:
        raise KeyError("语料版本不存在")
    return v


@router.get("/{asset}/versions/{version}/source")
def download(domain: str, asset: str, version: str):
    with database() as con:
        v = get_version(con, domain, asset, version)
        data = con.execute(
            "SELECT content FROM documents WHERE id=?", (v["document"],)
        ).fetchone()[0]
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(v["name"], safe="")
            },
        )


@router.get("/{asset}/versions/{version}/units")
def preview(
    domain: str,
    asset: str,
    version: str,
    q: str = "",
    page: int = 1,
    page_size: int = 5,
):
    with database() as con:
        v = get_version(con, domain, asset, version)
        sql = " FROM corpus_units WHERE version=? AND instr(lower(code||' '||location||' '||text),lower(?))>0"
        args = (v["id"], q.strip())
        total = con.execute("SELECT count(*)" + sql, args).fetchone()[0]
        size = max(1, min(100, page_size))
        page = max(1, min(page, (total + size - 1) // size))
        items = [
            dict(r)
            for r in con.execute(
                "SELECT code,location,text"
                + sql
                + " ORDER BY (code=? COLLATE NOCASE) DESC,rowid LIMIT ? OFFSET ?",
                (*args, q.strip(), size, (page - 1) * size),
            )
        ]
        return dict(items=items, total=total, page=page, page_size=size)


@router.get("/{asset}/versions/{version}/usage")
def usage(domain: str, asset: str, version: str):
    from .semantic import all_types, match, resolve

    with database() as con:
        get_version(con, domain, asset, version)
        tasks = [
            dict(t, status=t["status"].removesuffix("_v2").removesuffix("_graph"))
            for t in con.execute(
                """SELECT t.id,t.kind,t.name,t.status,t.library,l.name AS library_name
            FROM document_sources d JOIN task_docs td ON td.document=d.id JOIN tasks t ON t.id=td.task
            JOIN libraries l ON t.library=l.id WHERE d.corpus_version=? ORDER BY t.seq DESC""",
                (version,),
            )
        ]
        docs = {
            r["id"]: r["library"]
            for r in con.execute(
                "SELECT id,library FROM document_sources WHERE corpus_version=?",
                (version,),
            )
        }
        urls = {
            version_url(domain, asset, version),
            *(
                f"/api/libraries/{lib}/documents/{doc}/source"
                for doc, lib in docs.items()
            ),
        }
        types = all_types(con, domain)
        cited = {}
        for t in types.values():
            if any(e.get("url") in urls for e in t["evidence"]):
                linked = resolve(types, t["id"])
                cited[linked["id"]] = "生成证据"
        for (key,) in con.execute(
            """SELECT DISTINCT c.type_id FROM type_checks c JOIN semantic_types s
               ON c.type_id=s.id WHERE s.domain=?
               AND json_extract(c.payload,'$.evidence.corpus_version')=?""",
            (domain, version),
        ):
            linked = resolve(types, key)
            if linked:
                cited.setdefault(linked["id"], "生成证据")
        candidates = set()
        for row in con.execute(
            """SELECT c.id,tc.advice,a.type_id FROM document_sources d
              JOIN candidates c ON c.document=d.id JOIN task_candidates tc ON tc.candidate=c.id
              LEFT JOIN type_assignments a ON a.candidate=c.id WHERE d.corpus_version=?""",
            (version,),
        ):
            candidates.add(row["id"])
            advice = json.loads(row["advice"])
            t = (
                resolve(types, row["type_id"])
                or resolve(types, advice.get("type_id"))
                or match(types, advice.get("type"))
            )
            if t:
                cited.setdefault(t["id"], "候选关联")
        concepts = []
        for (lib,) in con.execute(
            "SELECT id FROM libraries WHERE domain=? ORDER BY id", (domain,)
        ):
            for r in effective_concepts(
                con, lib, *review_catalog_state(con, lib)
            ).values():
                evidence = [
                    e for part in [r, *r["forms"]] for e in part.get("evidence", [])
                ]
                evidence.append(r.get("definition_origin", {}).get("basis", {}))
                if any(
                    e.get("corpus_version") == version
                    or e.get("document") in docs
                    or e.get("url") in urls
                    for e in evidence
                ):
                    concepts.append(dict(id=r["id"], name=r["name"], library=lib))
        return dict(
            tasks=tasks,
            candidates=len(candidates),
            concepts=concepts,
            types=[
                dict(
                    id=k,
                    name=types[k]["name"],
                    status=types[k]["status"],
                    reason=reason,
                )
                for k, reason in cited.items()
            ],
        )
