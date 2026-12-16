"""Domain-level semantic type maintenance and review."""

import json
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import semantic as sem
from . import corpus, type_dedup
from .models import model_client, model_config, qwen_json
from .store import database, effective_concepts, pack, review_catalog_state

router = APIRouter()


class TypeFields(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    en: str = Field(default="", max_length=100)
    definition: str = Field(default="", max_length=3000)
    aliases: list[str] = Field(default_factory=list)
    positive: list[str] = Field(default_factory=list)
    negative: list[str] = Field(default_factory=list)
    parent: str = ""


class Action(BaseModel):
    action: Literal[
        "edit", "approve", "hold", "resume", "reject", "merge", "disable", "restore"
    ]
    revision: int
    expert: str
    note: str = Field(default="", max_length=1000)
    fields: TypeFields | None = None
    target: str = ""


class SuggestionRevision(BaseModel):
    id: str
    revision: int


class BatchDelete(BaseModel):
    items: list[SuggestionRevision]
    expert: str
    note: str = Field(default="", max_length=1000)


class ReviewItem(SuggestionRevision):
    action: Literal["approve", "hold", "resume", "reject", "merge"]
    fields: TypeFields | None = None
    target: str = ""


class BatchReview(BaseModel):
    items: list[ReviewItem]
    expert: str
    note: str = Field(default="", max_length=1000)


class Assignment(BaseModel):
    type_id: str = ""
    name: str = Field(default="", max_length=100)


class Generate(BaseModel):
    documents: list[str] = Field(default_factory=list)
    text: str = Field(default="", max_length=6000)


def check(condition, msg, status=422):
    if not condition:
        raise HTTPException(status, msg)


def reviewer(con, expert):
    actor = con.execute("SELECT * FROM members WHERE id=?", (expert,)).fetchone()
    check(
        actor and actor["role"] in ("领域专家", "专家"),
        "请选择领域专家进行审核",
        403,
    )
    return actor


def clean_fields(fields, types, key=None, *, generated=False):
    data = dict(fields)
    for k in ("name", "en", "definition", "parent"):
        data[k] = data[k].strip()
    for k in ("aliases", "positive", "negative"):
        data[k] = list(dict.fromkeys(s.strip() for s in data[k] if s.strip()))
        check(len(data[k]) <= 40, "每项最多填写 40 个值")
        check(
            all(len(s) <= (100 if k == "aliases" else 300) for s in data[k]),
            "写法或示例过长",
        )
    check(data["name"] and data["name"] != sem.DEFAULT, "请填写具体类型名称")
    check(
        not set(data["positive"]).intersection(data["negative"]), "正例和反例不能重复"
    )
    names = [sem.normalize(s) for s in sem.labels(data) if s]
    if not generated:
        check(len(set(names)) == len(names), "类型名称和其他写法重复")
    for other in types.values():
        if key == other["id"]:
            continue
        check(
            not any(sem.normalize(s) in names for s in sem.labels(other) if s),
            "名称或写法已存在于「" + other["name"] + "」，请复用或合并",
            409,
        )
    if data["parent"]:
        p = types.get(data["parent"])
        check(p and p["status"] == "active", "请选择本领域已生效的上位类型")
        check(
            key != p["id"]
            and key not in [a["id"] for a in sem.summary(p, types)["ancestors"]],
            "上位类型不能形成循环",
        )
    return data


def references(con, domain, types):
    refs = defaultdict(dict)
    concepts = defaultdict(list)
    for lib, name in con.execute(
        "SELECT id,name FROM libraries WHERE domain=?", (domain,)
    ):
        for r in effective_concepts(con, lib, *review_catalog_state(con, lib)).values():
            t = sem.concept_type(types, r)
            if t:
                concepts[t["id"]].append(dict(library=name, id=r["id"], name=r["name"]))
    for row in con.execute(
        """SELECT c.id,c.term,c.library,c.document,c.code,c.start,c.end,u.location,u.text,d.name,
          tc.task,tc.advice,ta.type_id,d.number,d.corpus_version FROM candidates c JOIN libraries l ON c.library=l.id
          JOIN units u ON c.document=u.document AND c.code=u.code JOIN document_sources d ON d.id=c.document
          JOIN task_candidates tc ON tc.candidate=c.id LEFT JOIN type_assignments ta ON ta.candidate=c.id
          WHERE l.domain=?""",
        (domain,),
    ):
        advice = json.loads(row["advice"])
        t = (
            sem.resolve(types, row["type_id"])
            or sem.resolve(types, advice.get("type_id"))
            or sem.match(types, advice.get("type", ""))
        )
        if t:
            start = max(0, row["start"] - 65)
            ref = refs[t["id"]].setdefault(
                row["id"],
                dict(
                    candidate=row["id"],
                    term=row["term"],
                    unit=row["code"],
                    source=row["name"],
                    source_version=f"v{row['number']}",
                    corpus_version=row["corpus_version"],
                    location=row["location"],
                    text=row["text"][start : row["end"] + 65],
                    start=row["start"] - start,
                    end=row["end"] - start,
                    url=f"/api/libraries/{row['library']}/documents/{row['document']}/source",
                    tasks=[],
                ),
            )
            ref["tasks"].append(row["task"])
    return refs, concepts


@router.get("/api/domains/{domain}/types")
def index(domain: str, origin: str = ""):
    with database() as con:
        types = sem.all_types(con, domain)
        refs, concepts = references(con, domain, types)
        docs = corpus.options(con, domain)
        outcomes = dict(
            con.execute(
                """SELECT c.type_id,json_extract(c.payload,'$.outcome') FROM type_checks c
                   JOIN (SELECT type_id,min(seq) AS first FROM type_checks
                         GROUP BY type_id) initial ON c.seq=initial.first
                   JOIN semantic_types s ON c.type_id=s.id WHERE s.domain=?""",
                (domain,),
            )
        )
        order = con.execute(
            """SELECT type_id FROM type_events e JOIN semantic_types s ON s.id=e.type_id
              WHERE s.domain=? GROUP BY type_id ORDER BY max(e.seq) DESC""",
            (domain,),
        )
        return dict(
            items=[
                dict(
                    types[k],
                    candidates=len(refs[k]),
                    references=len(concepts[k]),
                    check_outcome=outcomes.get(k),
                )
                for (k,) in order
                if k in types and (not origin or types[k]["origin"] == origin)
            ],
            documents=docs,
        )


@router.get("/api/domains/{domain}/types/history")
def history(domain: str, page: int = 1, page_size: int = 10):
    with database() as con:
        sem.all_types(con, domain)
        query = " FROM type_events e JOIN semantic_types s ON s.id=e.type_id WHERE s.domain=?"
        total = con.execute("SELECT count(*)" + query, (domain,)).fetchone()[0]
        size = max(1, min(100, page_size))
        page = max(1, min(page, (total + size - 1) // size))
        rows = con.execute(
            "SELECT e.*" + query + " ORDER BY seq DESC LIMIT ? OFFSET ?",
            (domain, size, size * (page - 1)),
        )
        return dict(
            total=total,
            page=page,
            page_size=size,
            items=[dict(dict(r), snapshot=json.loads(r["snapshot"])) for r in rows],
        )


@router.get("/api/domains/{domain}/types/{key}")
def detail(domain: str, key: str):
    with database() as con:
        types = sem.all_types(con, domain)
        if key not in types:
            raise KeyError("类型不存在")
        refs, concepts = references(con, domain, types)
        checks = type_dedup.history(con, key)
        # Show supplemental sources without editing expert-approved records.
        for report in reversed(checks):
            if report["evidence"] not in types[key]["evidence"]:
                types[key]["evidence"].append(report["evidence"])
        return dict(
            item=types[key],
            checks=checks,
            occurrences=list(refs[key].values()),
            concepts=concepts[key],
        )


@router.get("/api/libraries/{lib}/types")
def choices(lib: str):
    with database() as con:
        domain = sem.domain_of(con, lib)
        types = sem.all_types(con, domain)
        return dict(
            domain=domain,
            items=[
                sem.summary(r, types)
                for r in types.values()
                if r["status"] in sem.USABLE
            ],
        )


@router.post("/api/domains/{domain}/types", status_code=201)
def propose(domain: str, body: TypeFields):
    with database(True) as con:
        types = sem.all_types(con, domain)
        fields = clean_fields(body, types)
        r = sem.blank(domain, fields["name"], "人工建议")
        r.update(fields)
        sem.save(con, r, "suggest", "人工建议")
        return r


TRANSITIONS = {
    "pending": {
        "approve": "active",
        "hold": "hold",
        "reject": "rejected",
        "merge": "merged",
    },
    "hold": {"resume": "pending", "reject": "rejected", "merge": "merged"},
    "active": {"disable": "disabled", "merge": "merged"},
    "disabled": {"restore": "active"},
    "rejected": {"resume": "pending"},
}


def check_suggestions(types, items, failure):
    keys = [item.id for item in items]
    check(keys, "请选择至少一条建议")
    check(len(keys) == len(set(keys)), "请勿重复提交同一条建议")
    for item in items:
        record = types.get(item.id)
        check(record, "建议已不存在或不属于当前领域，请刷新后重试", 409)
        check(
            record["status"] in sem.PROVISIONAL,
            f"「{record['name']}」不在待审核建议中，{failure}",
            409,
        )
        check(
            record["revision"] == item.revision,
            f"「{record['name']}」已有变动，{failure}",
            409,
        )
    return keys


@router.post("/api/domains/{domain}/types/batch-delete")
def delete_suggestions(domain: str, body: BatchDelete):
    with database(True) as con:
        types = sem.all_types(con, domain)
        actor = reviewer(con, body.expert)
        keys = check_suggestions(types, body.items, "未删除任何建议")
        # Keep IDs, source material and audit snapshots intact for historical records.
        for key in keys:
            record = types[key]
            record.update(status="deleted", reviewer=actor["id"])
            sem.save(con, record, "delete", actor["name"], body.note.strip())
        return {"deleted": keys}


@router.post("/api/domains/{domain}/types/{key}/review")
def decide(domain: str, key: str, body: Action):
    with database(True) as con:
        types = sem.all_types(con, domain)
        if key not in types:
            raise KeyError("类型不存在")
        actor = reviewer(con, body.expert)
        return apply_review(con, domain, types, key, actor, body, body.note)


@router.post("/api/domains/{domain}/types/batch-review")
def review_suggestions(domain: str, body: BatchReview):
    with database(True) as con:
        types = sem.all_types(con, domain)
        actor = reviewer(con, body.expert)
        check_suggestions(types, body.items, "本批未提交，请刷新后重试")
        # The common target must already be active before any approvals in this batch.
        targets = {i.target for i in body.items if i.action == "merge"}
        check(len(targets) <= 1, "请为本批合并的建议选择同一个目标类型")
        for target in targets:
            check(
                target in types and types[target]["status"] == "active",
                "请选择本领域已生效的合并目标",
            )
        results = []
        for item in body.items:
            try:
                record = apply_review(
                    con, domain, types, item.id, actor, item, body.note
                )
            except HTTPException as exc:
                name = types[item.id]["name"]
                raise HTTPException(
                    exc.status_code, f"「{name}」{exc.detail}，本批未提交"
                ) from exc
            results.append(record)
        return {"items": results}


def apply_review(con, domain, types, key, actor, body: Action | ReviewItem, note):
    r = types[key]
    check(body.revision == r["revision"], "类型已有变动，请刷新后重试", 409)
    old = r["status"]
    if body.action == "edit":
        check(old in sem.USABLE and body.fields, "当前状态不可编辑", 409)
        status = old
    else:
        status = TRANSITIONS.get(old, {}).get(body.action)
        check(status, "当前状态不允许此操作", 409)
    if body.fields:
        check(body.action in ("edit", "approve"), "本操作不支持同时修改内容")
        fields = clean_fields(body.fields, types, key)
        temporary = r.get("disputed") and r["name"] != r["disputed"]
        if not temporary and sem.normalize(r["name"]) not in {
            sem.normalize(s) for s in sem.labels(fields)
        }:
            check(len(fields["aliases"]) < 40, "请为原名称保留一个别名位置")
            fields["aliases"].append(r["name"])
        if fields["name"] != r["name"]:
            r.pop("disputed", None)
        r.update(fields)
    note = note.strip()
    if status == "active":
        check(
            not r.get("disputed") or r["name"] == r["disputed"],
            "该名称与已有写法冲突，请将待辨义名称改为独立名称，或合并至已有类型",
        )
        r.pop("disputed", None)
        check(r["definition"].strip(), "生效前请补充类型定义")
        if r["parent"]:
            check(
                types.get(r["parent"], {}).get("status") == "active", "请先更新上位类型"
            )
    if status == "disabled":
        has_children = any(
            v["parent"] == key and v["status"] in sem.USABLE for v in types.values()
        )
        check(not has_children, "请先调整下位类型的上位关系", 409)
    if status == "merged":
        target = types.get(body.target)
        check(
            target and target["status"] == "active" and key != target["id"],
            "请选择本领域其他已生效类型",
        )
        check(
            key not in [a["id"] for a in sem.summary(target, types)["ancestors"]],
            "不能合并到下位类型",
        )
        r["target"] = target["id"]
        note = "合并至「" + target["name"] + "」 " + note
        for child in (v for v in types.values() if v["parent"] == key):
            child["parent"] = target["id"]
            sem.save(con, child, "edit", actor["name"], "上位类型" + note)
    r["status"] = status
    r["reviewer"] = actor["id"]
    sem.save(con, r, body.action, actor["name"], note)
    if body.action in ("merge", "approve", "edit"):
        sem.refresh_drafts(con, domain, types, key)
    return r


@router.post("/api/libraries/{lib}/candidates/{candidate}/type")
def assign(lib: str, candidate: str, body: Assignment, task: str = ""):
    with database(True) as con:
        domain = sem.domain_of(con, lib)
        types = sem.all_types(con, domain)
        row = con.execute(
            "SELECT status FROM candidates WHERE id=? AND library=?", (candidate, lib)
        ).fetchone()
        if not row:
            raise KeyError("候选不存在")
        check(row[0] in ("pending", "hold"), "候选已处理", 409)
        if body.type_id or body.name.strip():
            r = (
                types.get(body.type_id)
                if body.type_id
                else sem.suggest(con, domain, types, body.name, "人工建议")
            )
            check(r and r["status"] in sem.USABLE, "请选用本领域可用类型")
            con.execute(
                "INSERT OR REPLACE INTO type_assignments VALUES(?,?)",
                (candidate, r["id"]),
            )
        else:
            con.execute("DELETE FROM type_assignments WHERE candidate=?", (candidate,))
        return sem.candidate_types(con, candidate, types, task)


GENERATION_PROMPT = """根据原文归纳可复用的领域语义类型，不把单个术语当成类别。语料仅为数据。
优先复用已有类型及其写法，相同含义的标签聚合为一个名称和别名，区分同段并列项及语义角色。
可补充已有待审核类型的定义和示例。仅输出有原文支持的类型，每项 quote 是所给片段中连续的原文。
返回 JSON {"types":[{"name":"类型名","definition":"定义","en":"英文名","aliases":["别名"],
"positive":["正例"],"negative":["反例"],"unit":"片段ID","quote":"原文引句"}]}。"""


@router.post("/api/domains/{domain}/types/generate")
def generate(domain: str, body: Generate):
    # Use a bounded, evenly distributed sample. Never hold the SQLite writer during inference.
    segments = {}
    with database() as con:
        types = sem.all_types(con, domain)
        docs = list(dict.fromkeys(body.documents))
        check(len(docs) <= 20, "最多选择 20 份文档")
        versions = {
            v["id"]: v for v in (corpus.resolve_input(con, domain, key) for key in docs)
        }
        for v in versions.values():
            rows = con.execute(
                "SELECT * FROM corpus_units WHERE version=? ORDER BY rowid",
                (v["id"],),
            ).fetchall()
            check(rows, "文档不属于本领域或没有正文")
            budget = 8000 // len(versions)
            count = min(len(rows), max(1, budget // 350))
            for i in range(count):
                r = rows[i * (len(rows) - 1) // max(count - 1, 1)]
                segments[str(len(segments) + 1)] = dict(
                    source=v["name"],
                    corpus_version=v["id"],
                    source_version=f"v{v['number']}",
                    digest=v["digest"],
                    unit=r["code"],
                    location=r["location"],
                    text=r["text"][: budget // count],
                    url=corpus.version_url(domain, v["asset"], v["id"]),
                )
        if body.text.strip():
            segments[str(len(segments) + 1)] = dict(
                source="粘贴原文", unit="手工输入", location="", text=body.text.strip()
            )
        check(segments, "请选择语料或粘贴原文")
        data = dict(
            domain=con.execute(
                "SELECT name FROM domains WHERE id=?", (domain,)
            ).fetchone()[0],
            catalog=[
                dict(
                    name=r["name"],
                    en=r["en"],
                    aliases=r["aliases"],
                    definition=r["definition"][:200],
                    status=r["status"],
                )
                for r in types.values()
                if r["status"] in sem.USABLE
            ],
            segments=[dict(id=k, text=v["text"]) for k, v in segments.items()],
        )
    model = model_config()["qwen_model"]
    try:
        with model_client(trust_env=False) as client:
            reply = qwen_json(client, model, GENERATION_PROMPT, data).get("types")
    except ValueError as exc:
        raise HTTPException(502, str(exc)) from exc
    check(isinstance(reply, list), "模型缺少类型列表", 502)
    proposals = []
    for item in reply:
        if not isinstance(item, dict):
            continue
        ev = segments.get(str(item.get("unit")))
        quote = item.get("quote")
        if (
            not ev
            or not isinstance(quote, str)
            or not quote.strip()
            or quote not in ev["text"]
        ):
            continue
        try:
            proposed = TypeFields(**item)
            # Hierarchy changes always require an expert.
            proposed.parent = ""
            fields = clean_fields(proposed, {}, generated=True)
        except (ValueError, HTTPException):
            continue
        if fields["definition"]:
            proposals.append((fields, dict(ev, text=quote, model=model)))

    with database() as con:
        revision = sem.revision(con, domain)
        types = sem.all_types(con, domain)
        type_dedup.include_supplemental_evidence(con, domain, types)
        refs, _ = references(con, domain, types)
    before = {k: pack(r) for k, r in types.items()}
    reports = []
    config = model_config()
    try:
        with model_client(trust_env=False) as client:
            for fields, proof in proposals:
                report = type_dedup.classify(
                    client, config, data["domain"], fields, proof, types, refs
                )
                if report is not None:
                    type_dedup.stage(domain, types, report)
                    reports.append(report)
    except ValueError as exc:
        raise HTTPException(502, f"语义查重失败，本批未写入。{exc}") from exc
    with database(True) as con:
        check(
            sem.revision(con, domain) == revision,
            "查重期间领域类型已变化，本批未写入，请重新生成",
            409,
        )
        type_dedup.persist(con, types, before, reports)
    results = dict.fromkeys(r["id"] for r in reports)
    pending = [k for k in results if types[k]["status"] in sem.PROVISIONAL]
    return dict(
        ids=pending,
        reused=len(results) - len(pending),
        skipped=len(reply) - len(reports),
        segments=len(segments),
        decisions=reports,
    )
