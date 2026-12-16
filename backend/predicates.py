"""Domain-scoped, explicit feedback. Published rows form an append-only catalogue."""

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import ontology, semantic
from .ontology import Decision
from .store import database, now, pack, uid
from .type_api import reviewer

router = APIRouter()


class Proposal(BaseModel):
    relation: str = Field(min_length=1, max_length=200)
    target: str = ""
    name: str = Field(default="", max_length=80)
    definition: str = Field(default="", max_length=1500)
    subject_type: str = ""
    object_type: str = ""
    note: str = Field(default="", max_length=1000)


def validate(p, catalog, types):
    if not p["target"] and not p.get("definition", "").strip():
        raise HTTPException(422, "新增谓词须填写定义")
    for field in ("subject_type", "object_type"):
        if p[field] and types.get(p[field], {}).get("status") != "active":
            raise HTTPException(422, "请选择当前领域的生效语义类型")
    if p["target"] and not any(
        v["id"] == p["target"]
        and v["enabled"]
        and v["name"] == p["name"]
        and v["subject_type"] == p["subject_type"]
        and v["object_type"] == p["object_type"]
        and v["revision"] == p.get("base", v["revision"])
        for v in catalog["predicates"]
    ):
        raise HTTPException(409, "目标谓词已变更，请重新核对表达及适用类型")
    for existing in catalog["predicates"]:
        if existing["id"] == p["id"]:
            if p["raw"].casefold() in {s.casefold() for s in existing["expressions"]}:
                raise HTTPException(409, "此谓词已收录该表达")
        elif semantic.normalize(existing["name"]) == semantic.normalize(p["name"]):
            raise HTTPException(409, "已有同名谓词，请选择补充表达")


@router.get("/api/domains/{domain}/predicates")
def catalog(domain: str):
    with database() as con:
        types = semantic.all_types(con, domain)
        feedback = [
            dict(dict(row), proposal=json.loads(row["proposal"]))
            for row in con.execute(
                """SELECT f.*,r.expert AS returned_by,r.created AS returned_at,r.note AS return_note
                FROM predicate_feedback f LEFT JOIN feedback_returns r ON f.id=r.id
                WHERE f.domain=? ORDER BY f.rowid DESC""",
                (domain,),
            )
        ]
        return dict(
            ontology.catalogue(con, domain, enabled_only=True),
            feedback=feedback,
            types=[
                {"id": k, "name": v["name"]}
                for k, v in types.items()
                if v["status"] == "active"
            ],
        )


@router.post("/api/tasks/{task}/predicate-feedback", status_code=201)
def propose(task: str, body: Proposal):
    # Derive the domain, raw expression and citation from the immutable graph,
    # never from editable form fields.
    doc, _, _ = body.relation.partition("/")
    with database(True) as con:
        row = con.execute(
            """SELECT l.domain,d.graph,d.name FROM task_docs d JOIN tasks t ON t.id=d.task
               JOIN libraries l ON l.id=t.library WHERE d.task=? AND d.document=?
               AND t.kind='graph' AND d.status='complete'""",
            (task, doc),
        ).fetchone()
        if not row:
            raise KeyError("未找到已完成的图谱文档")
        domain = row["domain"]
        graph = json.loads(row["graph"])
        r = next((r for r in graph["relations"] if r["id"] == body.relation), None)
        if not r or not r.get("raw_predicate"):
            raise KeyError("未找到带原始谓词的关系")
        current = ontology.catalogue(con, domain)
        raw = r["raw_predicate"]
        if body.target:
            target = next(
                (
                    v
                    for v in current["predicates"]
                    if v["id"] == body.target and v["enabled"]
                ),
                None,
            )
            if not target:
                raise HTTPException(422, "请选择当前领域已发布的谓词")
            p = {k: target[k] for k in ("id", "name", "subject_type", "object_type")}
        else:
            name = body.name.strip()
            if not name:
                raise HTTPException(422, "请填写规范谓词")
            ontology.check_new_name(con, domain, name)
            p = {
                "id": uid("PR"),
                "name": name,
                "definition": body.definition.strip(),
                "subject_type": body.subject_type,
                "object_type": body.object_type,
            }
        labels = {n["id"]: n["name"] for n in graph["nodes"]}
        evidence = graph["evidence"][r["evidence"]]
        p.update(
            raw=raw,
            note=body.note.strip(),
            target=body.target,
            base=target["revision"] if body.target else 0,
            document=row["name"],
            unit=evidence["unit"],
            subject=labels[r["subject"]],
            object=labels[r["object"]],
            polarity=r["polarity"],
            modality=r["modality"],
        )
        validate(p, current, semantic.all_types(con, domain))
        if con.execute(
            """SELECT 1 FROM predicate_feedback WHERE task=? AND relation=?
                    AND status IN ('pending','approved')""",
            (task, body.relation),
        ).fetchone():
            raise HTTPException(409, "这条关系已有待审核或待发布的反馈")
        key = uid("PF")
        con.execute(
            """INSERT INTO predicate_feedback(id,domain,task,relation,proposal,created,status)
                    VALUES(?,?,?,?,?,?,'pending')""",
            (key, domain, task, body.relation, pack(p), now()),
        )
        return {"id": key, "status": "pending"}


@router.post("/api/domains/{domain}/predicate-feedback/{key}")
def decide(domain: str, key: str, body: Decision):
    with database(True) as con:
        reviewer(con, body.expert)
        row = con.execute(
            "SELECT * FROM predicate_feedback WHERE domain=? AND id=?", (domain, key)
        ).fetchone()
        if not row:
            raise KeyError("未找到本领域的谓词反馈")
        publish = body.action == "publish"
        if row["status"] == "approved" and body.action == "reject":
            con.execute(
                "INSERT INTO feedback_returns VALUES(?,?,?,?)",
                (key, body.expert, now(), body.note.strip()),
            )
            con.execute(
                "UPDATE predicate_feedback SET status='rejected' WHERE id=?", (key,)
            )
            return {"status": "rejected"}
        if row["status"] != ("approved" if publish else "pending"):
            raise HTTPException(409, "反馈状态已变化，请刷新后重试")
        proposal = json.loads(row["proposal"])
        current = ontology.catalogue(con, domain)
        if body.action != "reject":
            validate(proposal, current, semantic.all_types(con, domain))
        if publish:
            version = current["version"] + 1
            con.execute(
                """UPDATE predicate_feedback SET publisher=?,published=?,version=?,
                         status='published' WHERE id=?""",
                (body.expert, now(), version, key),
            )
            return {"status": "published", "version": version}
        status = "approved" if body.action == "approve" else "rejected"
        con.execute(
            """UPDATE predicate_feedback SET reviewer=?,reviewed=?,review_note=?,status=?
                     WHERE id=?""",
            (body.expert, now(), body.note.strip(), status, key),
        )
        return {"status": status}
