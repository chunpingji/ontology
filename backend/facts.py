"""Expert reviews are separate from graph exports and ontology governance."""

import json
from typing import Literal

from fastapi import APIRouter
from pydantic import Field

from . import fact_groups, fact_imports
from .fact_sources import Statement, StrictInput, read_facts, validate_statement
from .store import database, now, pack
from .type_api import check, reviewer

router = APIRouter(prefix="/api/domains/{domain}")


class Review(StrictInput):
    task: str = Field(min_length=1)
    revision: int = Field(ge=0)
    expert: str
    action: Literal["confirmed", "corrected", "rejected", "reopen"]
    note: str = Field(default="", max_length=1000)
    statement: Statement | None = None


class Authorization(StrictInput):
    task: str
    batch: str
    expert: str


def lookup(con, domain, task, key):
    item = next((r for r in read_facts(con, domain, task) if r["id"] == key), None)
    check(item, "当前领域和任务中找不到这条事实", 404)
    return item


@router.get("/facts")
def facts(
    domain: str,
    task: str = "",
    library: str = "",
    corpus_version: str = "",
    source: str = "",
    method: str = "",
    status: str = "",
    mapping: str = "",
    conclusion: str = "",
    q: str = "",
):
    with database() as con:
        return fact_groups.board(
            con,
            domain,
            {
                "task": task,
                "library": library,
                "corpus_version": corpus_version,
                "source": source,
                "method": method,
                "status": status,
                "mapping": mapping,
            },
            q.strip(),
            conclusion,
        )


@router.get("/facts/{key}")
def detail(domain: str, key: str, task: str):
    with database() as con:
        item = lookup(con, domain, task, key)
        item["history"] = [
            {**dict(r), "snapshot": json.loads(r["snapshot"])}
            for r in con.execute(
                """SELECT action,revision,actor,note,created,snapshot
                            FROM fact_reviews WHERE fact=? ORDER BY revision DESC""",
                (key,),
            )
        ]
        # Keep previous evidence decisions discoverable after a correction changes its signature.
        item["annotations"] = [
            {**dict(r), "sources": json.loads(r["sources"])}
            for r in con.execute(
                """SELECT * FROM fact_annotations WHERE domain=?
                 AND (evidence=? OR instr(sources,?)>0) ORDER BY created DESC,revision DESC""",
                (domain, fact_groups.evidence_key(item), key),
            )
        ]
        if item["batch"]:
            batch = con.execute(
                "SELECT actor,created,metadata FROM fact_imports WHERE batch=?",
                (item["batch"],),
            ).fetchone()
            item["imported"] = {
                **dict(batch),
                "metadata": json.loads(batch["metadata"]),
            }
        return item


@router.post("/facts/{key}/review")
def review(domain: str, key: str, body: Review):
    with database(True) as con:
        reviewer(con, body.expert)
        item = lookup(con, domain, body.task, key)
        check(
            item["revision"] == body.revision, "审核记录已更新，请刷新后重新核对", 409
        )
        check(
            (body.action == "reopen") == (item["status"] != "unreviewed"),
            "已审核的事实须先重新打开，待审事实不能重复打开",
            409,
        )
        check(body.action == "confirmed" or body.note.strip(), "请填写审核说明")
        check(
            (body.action == "corrected") == bool(body.statement),
            "仅修订时须提交修订后的陈述",
        )
        value = body.statement.dict() if body.statement else item["statement"]
        if body.action == "corrected":
            check(value != item["statement"], "未修改陈述，请直接确认")
        if body.action in fact_groups.APPROVED:
            validate_statement(
                value,
                item["quotes"],
                item["original"]["predicate"]
                if item["raw"].get("predicate_source") == "structure"
                else None,
            )
        status = "unreviewed" if body.action == "reopen" else body.action
        revision = body.revision + 1
        con.execute(
            """INSERT INTO fact_reviews
            (fact,revision,task,document,source,reference,batch,actor,created,note,action,original,snapshot)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                revision,
                body.task,
                item["document"],
                item["source"],
                item["ref"],
                item["batch"],
                body.expert,
                now(),
                body.note.strip(),
                status,
                pack(item["original"]),
                pack(value),
            ),
        )
        return {"id": key, "revision": revision, "status": status}


@router.post("/fact-groups")
def group(domain: str, body: fact_groups.Annotation):
    with database(True) as con:
        reviewer(con, body.expert)
        return fact_groups.annotate(con, domain, body)


@router.get("/fact-imports")
def preview(domain: str, task: str):
    with database() as con:
        return fact_imports.preview(con, domain, task)


@router.post("/fact-imports")
def authorize(domain: str, body: Authorization):
    with database(True) as con:
        reviewer(con, body.expert)
        return fact_imports.authorize(con, domain, body.task, body.batch, body.expert)
