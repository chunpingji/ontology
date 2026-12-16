"""Explicit expert handoff from reviewed document evidence to existing modeling queues."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError

from . import fact_groups, lifecycle, ontology, semantic
from . import model_store as log
from .fact_sources import StrictInput, fingerprint
from .store import (
    database,
    effective_concepts,
    pack,
    review_catalog_state,
    snapshot,
    uid,
)
from .type_api import TypeFields, check, clean_fields, reviewer

router = APIRouter(prefix="/api/domains/{domain}/modeling")


class Citation(StrictInput):
    id: str
    token: str
    rows: list[str] = Field(min_items=1)


class Fields(StrictInput):
    kind: Literal[
        "fact",
        "existing",
        "concept",
        "alias",
        "binding",
        "class",
        "parent",
        "predicate",
        "data_property",
        "expression",
        "scope",
    ]
    name: str = Field(default="", max_length=160)
    definition: str = Field(default="", max_length=1500)
    reason: str = Field(min_length=1, max_length=1000)
    context: str = Field(default="", max_length=1000)
    library: str = ""
    concept: str = ""
    target: str = ""
    parent: str = ""
    class_id: str = ""
    link: Literal["class", "subclass", "type_only", "instance", "resource"] = (
        "type_only"
    )
    resource_id: str = Field(default="", max_length=300)
    subject_type: str = ""
    object_type: str = ""
    datatype: ontology.DataType = "string"
    unit: str = Field(default="", max_length=50)
    zh: list[str] = Field(default_factory=list, max_items=100)
    en: list[str] = Field(default_factory=list, max_items=100)


class Create(StrictInput):
    expert: str
    items: list[Citation] = Field(min_items=1, max_items=500)
    fields: Fields
    base: str


class Action(StrictInput):
    expert: str
    revision: int = Field(ge=1)
    action: Literal[
        "edit",
        "append",
        "refresh",
        "reconfirm",
        "merge",
        "submit",
        "return",
        "reject",
        "reopen",
        "transfer",
        "close",
    ]
    note: str = Field(default="", max_length=1000)
    target: str = ""
    target_revision: int = 0
    items: list[Citation] = Field(default_factory=list, max_items=500)
    fields: Fields | None = None
    base: str = ""
    evidence_base: str = ""


def evidence_index(con, domain):
    return {i["id"]: i for i in fact_groups.assemble(con, domain)}


def collect(index, items):
    check(len({c.id for c in items}) == len(items), "同一证据的记录请合并选择")
    result = []
    seen = set()
    for choice in items:
        item = index.get(choice.id)
        check(
            item and item["token"] == choice.token,
            "证据或原文审核已变化，请重新选择",
            409,
        )
        rows = [r for r in item["rows"] if r["id"] in choice.rows]
        check(
            len(rows) == len(choice.rows) and not seen.intersection(choice.rows),
            "所选记录重复或不属于该证据",
        )
        seen.update(choice.rows)
        result.append(
            {
                **{
                    k: item[k]
                    for k in (
                        "id",
                        "token",
                        "group",
                        "name",
                        "role",
                        "note",
                        "actor",
                        "revision",
                        "conflict",
                    )
                },
                "classification": fact_groups.classification(item, rows),
                "rows": [
                    {
                        **fact_groups.public(r),
                        "original": r["original"],
                        "quotes": r["quotes"],
                    }
                    for r in rows
                ],
            }
        )
    return result


def combine(index, prior, extra, refresh=False):
    # Re-resolve an explicit refresh by stable fact ID, even after a correction split the evidence.
    selected = {r["id"] for c in [*prior, *extra] for r in c["rows"]}
    if not refresh:
        check(not stale(index, [*prior, *extra]), "关联证据有变化，请先更新快照", 409)
    choices = []
    for item in index.values():
        ids = [r["id"] for r in item["rows"] if r["id"] in selected]
        if ids:
            choices.append(Citation(id=item["id"], token=item["token"], rows=ids))
    check(sum(len(c.rows) for c in choices) == len(selected), "原始证据已不可用", 409)
    return collect(index, choices)


def stale(index, citations):
    return any(index.get(c["id"], {}).get("token") != c["token"] for c in citations)


def resources(con, domain):
    types = semantic.all_types(con, domain)
    base = log.versions(con, domain)
    _, preds, links, attributes = ontology.published_resources(con, domain)
    existing = {
        k: r
        for k, r in log.changes(con, domain).items()
        if r["status"] in ("pending", "approved")
    }
    for k, t in types.items():
        if t["status"] in semantic.PROVISIONAL:
            existing[k] = {
                "id": k,
                "kind": "class",
                "status": t["status"],
                "name": t["name"],
                "proposal": {"definition": t["definition"], "revision": t["revision"]},
            }
    return {
        "base": fingerprint([base, existing]),
        "versions": base,
        "existing": existing,
        "types": [
            {
                k: t[k]
                for k in (
                    "id",
                    "name",
                    "en",
                    "aliases",
                    "definition",
                    "parent",
                    "revision",
                )
            }
            for t in types.values()
            if t["status"] == "active"
        ],
        "predicates": preds,
        "data_properties": ontology.attribute_view(types, attributes),
        "bindings": list(links.values()),
    }


def prepare(con, domain, fields, resource, base):
    check(base == resource["base"], "候选资源或本体版本有变化，请刷新后核对", 409)
    f = fields.dict()
    for k, v in f.items():
        if isinstance(v, str):
            f[k] = v.strip()
    check(f["reason"], "请填写建模依据")
    kind = f["kind"]
    if kind != "data_property":
        f.pop("datatype")
        f.pop("unit")
    basis = {
        "version": resource["versions"]["version"],
        "classes": resource["versions"]["classes"],
    }
    if kind == "existing":
        ref = resource["existing"].get(f["target"])
        check(ref, "关联项不在当前领域的待审或待发布队列", 409)
        f["name"] = ref["name"]
        basis["existing"] = ref
    if kind in ("binding", "concept", "alias"):
        lib = f["library"]
        version = ontology.library_info(con, domain, lib)
        basis["library"] = version
        if kind != "concept":
            concept = next(
                (c for c in snapshot(con, lib, version) if c["id"] == f["concept"]),
                None,
            )
            check(concept, "请选择该词库已发布的概念")
            basis["concept_name"] = concept["name"]
            if kind == "binding":
                f["name"] = concept["name"]
                basis["binding"] = next(
                    (
                        v
                        for v in resource["bindings"]
                        if v["library"] == lib and v["concept"] == f["concept"]
                    ),
                    None,
                )
            else:
                basis["draft"] = fingerprint(
                    review_catalog_state(con, lib)[1].get(f["concept"])
                )
    if kind in ("expression", "scope"):
        pred = resource["predicates"].get(f["target"])
        check(pred and pred["enabled"], "请选择已发布且启用的谓词")
        f["name"] = pred["name"]
        basis["predicate"] = pred
    types = {t["id"]: t for t in resource["types"]}
    if kind == "parent":
        t = types.get(f["target"])
        check(t, "请选择待修订的生效类")
        basis["type"] = t
        f["name"] = t["name"]
    for key in ("subject_type", "object_type", "class_id", "parent"):
        if f[key]:
            check(f[key] in types, "目标类未生效或不属于当前领域")
    check(f["name"], "请填写建议名称或选择目标资源")
    return f, basis


def signature(f):
    kind = f["kind"]
    if kind == "data_property":
        return [
            kind,
            f["class_id"],
            semantic.normalize(f["name"]),
            f["datatype"],
            f["unit"],
        ]
    if kind in ("existing", "parent", "scope"):
        return [kind, f["target"]]
    if kind == "expression":
        return [
            kind,
            f["target"],
            sorted(semantic.normalize(x) for x in f["zh"] + f["en"]),
        ]
    if kind == "binding":
        return [
            kind,
            f["library"],
            f["concept"],
            f["link"],
            f["class_id"],
            f["resource_id"],
        ]
    return [
        kind,
        f["library"] if kind in ("alias", "concept") else "",
        f["concept"] if kind == "alias" else "",
        semantic.normalize(f["name"]),
    ]


def validate_fields(con, domain, f, basis, citations):
    k = f["kind"]
    if k in ("class", "concept", "predicate", "data_property"):
        check(f["definition"], "请填写定义")
    if k == "data_property":
        check(
            f["class_id"] and len(f["name"]) <= 80,
            "请选择所属类，属性名称最多 80 个字符",
        )
        check(
            not f["unit"] or f["datatype"] in ("decimal", "integer"),
            "仅数值属性支持单位",
        )
    if k in ("predicate", "expression"):
        check(
            any(r["located"] for c in citations for r in c["rows"]),
            "缺少可定位的原文谓词，不能转为谓词或表达建议",
        )
        if k == "expression":
            check(any(v.strip() for v in f["zh"] + f["en"]), "请填写新增表达")
    if k == "binding":
        check(
            f["resource_id"] if f["link"] == "resource" else f["class_id"],
            "请设置映射目标",
        )
    if k == "concept":
        check(f["class_id"], "请选择概念类型")
    if k in ("class", "parent"):
        types = semantic.all_types(con, domain)
        old = basis.get("type", {})
        body = TypeFields(
            name=f["name"],
            definition=f["definition"] or old.get("definition", ""),
            parent=f["parent"],
        )
        clean_fields(body, types, old.get("id"))
        if old:
            check(
                old["parent"] != f["parent"] or body.definition != old["definition"],
                "类定义及上位关系未变化",
            )
    if k == "predicate":
        ontology.check_new_name(con, domain, f["name"])
        check(
            not any(
                semantic.normalize(p["name"]) == semantic.normalize(f["name"])
                for p in ontology.published(con, domain)[1].values()
            ),
            "已有同名谓词，请选择补充表达或调整范围",
            409,
        )


def handoff(con, domain, key, expert, f, basis):
    kind = f["kind"]
    note = (key + " · " + f["reason"])[:1000]
    if kind == "existing":
        return {
            "id": f["target"],
            "kind": "type" if basis["existing"]["kind"] == "class" else "change",
        }
    if kind in ("class", "parent"):
        if kind == "parent":
            # Existing classes take effect immediately on edit. Keep an explicit editor confirmation.
            return {"id": f["target"], "kind": "type_edit"}
        r = semantic.blank(domain, f["name"], "人工建议")
        r.update(definition=f["definition"], parent=f["parent"])
        semantic.save(con, r, "suggest", expert["name"], note)
        return {"id": r["id"], "kind": "type"}
    if kind in ("concept", "alias"):
        lib = f["library"]
        records = effective_concepts(con, lib, *review_catalog_state(con, lib))
        if kind == "concept":
            check(
                not any(
                    semantic.normalize(c["name"]) == semantic.normalize(f["name"])
                    for c in records.values()
                ),
                "词库已有同名概念，请核对后复用",
                409,
            )
            t = semantic.all_types(con, domain)[f["class_id"]]
            record = {
                "id": uid("C"),
                "name": f["name"],
                "definition": f["definition"],
                "type": t["name"],
                "type_id": t["id"],
                "en": "",
                "forms": [],
            }
        else:
            record = records[f["concept"]]
            names = [
                record["name"],
                record.get("en", ""),
                *[v["text"] for v in record["forms"]],
            ]
            check(
                not any(
                    semantic.normalize(v) == semantic.normalize(f["name"])
                    for v in names
                ),
                "该概念已收录这一写法",
                409,
            )
            record.pop("derived_from", None)
            record["forms"].append(
                {
                    "text": f["name"],
                    "type": "同义词",
                    "language": "中文"
                    if ontology.language(f["name"]) == "zh"
                    else "英文",
                    "evidence": [],
                }
            )
        lifecycle.validate_edit(con, lib, record)
        con.execute(
            "INSERT OR REPLACE INTO drafts VALUES(?,?,?)",
            (lib, record["id"], pack(record)),
        )
        return {"kind": "draft", "id": record["id"], "library": lib}
    if kind == "data_property":
        body = ontology.DataProperty(
            name=f["name"],
            definition=f["definition"],
            class_id=f["class_id"],
            datatype=f["datatype"],
            unit=f["unit"],
            note=note,
        )
        out = ontology.submit_attribute(con, domain, body)
    elif kind == "binding":
        body = ontology.Binding(
            library=f["library"],
            library_version=basis["library"],
            concept=f["concept"],
            link=f["link"],
            resource_id=f["resource_id"],
            class_id=f["class_id"],
            base=(basis.get("binding") or {}).get("revision", 0),
            note=note,
        )
        out = ontology.submit_binding(con, domain, body)
    else:
        prior = basis.get("predicate")
        values = {
            k: f[k]
            for k in ("name", "definition", "subject_type", "object_type", "zh", "en")
        }
        if prior:
            values = {k: prior[k] for k in values}
            if kind == "expression":
                for lang in ("zh", "en"):
                    values[lang] = prior[lang] + f[lang]
            else:
                values.update(
                    subject_type=f["subject_type"], object_type=f["object_type"]
                )
            values.update(
                id=prior["id"],
                base=prior["revision"],
                inverse_id=prior.get("inverse_id", ""),
            )
        out = ontology.submit_predicate(
            con, domain, ontology.Predicate(**values, note=note)
        )
    return {"kind": "change", "id": out["id"]}


def summary(record):
    citations = record["citations"]
    return {
        **{k: v for k, v in record.items() if k not in ("citations", "basis")},
        "groups": list(dict.fromkeys(c["name"] for c in citations)),
        "count": len(citations),
        "support": sum(c["classification"] == "support" for c in citations),
        "counter": sum(c["classification"] == "counter" for c in citations),
    }


@router.get("")
def index(domain: str):
    with database() as con:
        return {
            **resources(con, domain),
            "items": [summary(r) for r in log.latest(con, domain, "suggestion")],
        }


@router.get("/{key}")
def detail(domain: str, key: str):
    with database() as con:
        r = log.current(con, domain, "suggestion", key)
        r["stats"] = fact_groups.count(r["citations"])
        idx = evidence_index(con, domain)
        r["stale"] = stale(idx, r["citations"])
        if r["stale"] and r["status"] == "transferred":
            try:
                r["latest_citations"] = combine(idx, r["citations"], [], True)
                r["evidence_base"] = fingerprint(r["latest_citations"])
            except HTTPException as e:
                if e.status_code != 409:
                    raise
                r["evidence_error"] = e.detail
        r["history"] = [summary(v) for v in log.history(con, domain, "suggestion", key)]
        return r


@router.get("/{key}/revisions/{revision}")
def revision_detail(domain: str, key: str, revision: int):
    with database() as con:
        record = next(
            (
                v
                for v in log.history(con, domain, "suggestion", key)
                if v["revision"] == revision
            ),
            None,
        )
        check(record, "未找到指定修订", 404)
        record["stats"] = fact_groups.count(record["citations"])
        return record


@router.post("", status_code=201)
def create(domain: str, body: Create):
    with database(True) as con:
        reviewer(con, body.expert)
        fields, basis = prepare(
            con, domain, body.fields, resources(con, domain), body.base
        )
        citations = collect(evidence_index(con, domain), body.items)
        return log.append(
            con,
            domain,
            "suggestion",
            uid("MS"),
            0,
            body.expert,
            "create",
            fields["reason"],
            status="draft",
            fields=fields,
            basis=basis,
            citations=citations,
            destination=None,
        )


@router.post("/{key}")
def act(domain: str, key: str, body: Action):
    with database(True) as con:
        actor = reviewer(con, body.expert)
        r = log.current(con, domain, "suggestion", key, body.revision)
        status = r["status"]
        action = body.action
        actions = {
            "draft": {"edit", "append", "refresh", "submit", "merge", "close"},
            "submitted": {"transfer", "reject", "return"},
            "transferred": {"reconfirm"},
            "rejected": {"reopen"},
            "closed": {"reopen"},
        }
        check(
            action in actions.get(status, set()), "建议状态已变化，当前操作不可用", 409
        )
        f, basis, citations = r["fields"], r["basis"], r["citations"]
        dest = None
        if action in ("reject", "return", "reopen", "close", "merge", "reconfirm"):
            check(body.note.strip(), "请填写操作说明")
        if action == "reconfirm":
            idx = evidence_index(con, domain)
            check(stale(idx, citations), "来源未变化，无需重新核对", 409)
            citations = combine(idx, citations, [], True)
            check(
                body.evidence_base == fingerprint(citations),
                "证据再次变化，请刷新后核对",
                409,
            )
            dest = r["destination"]
        elif action == "edit":
            check(body.fields, "缺少建议内容")
            f, basis = prepare(
                con, domain, body.fields, resources(con, domain), body.base
            )
        elif action in ("append", "refresh", "merge"):
            idx = evidence_index(con, domain)
            if action == "append":
                check(body.items, "请选择需要追加的证据")
                combined = combine(idx, citations, collect(idx, body.items))
                check(
                    sum(len(c["rows"]) for c in combined)
                    > sum(len(c["rows"]) for c in citations),
                    "这些证据已全部关联",
                    409,
                )
                citations = combined
            elif action == "refresh":
                citations = combine(idx, citations, [], True)
                f, basis = prepare(
                    con, domain, Fields(**f), resources(con, domain), body.base
                )
            else:
                target = log.current(
                    con, domain, "suggestion", body.target, body.target_revision
                )
                check(
                    key != body.target
                    and target["status"] == "draft"
                    and f["kind"] == target["fields"]["kind"],
                    "只能合并至同类的其他草稿",
                )
                check(
                    all(
                        f[k] == target["fields"][k]
                        for k in ("library", "target", "concept")
                    )
                    and (
                        f["kind"] != "data_property"
                        or signature(f) == signature(target["fields"])
                    ),
                    "不同资源的建议不可合并",
                )
                combined = combine(idx, target["citations"], citations)
                log.append(
                    con,
                    domain,
                    "suggestion",
                    body.target,
                    body.target_revision,
                    body.expert,
                    "receive",
                    key + " · " + body.note,
                    status="draft",
                    fields=target["fields"],
                    basis=target["basis"],
                    citations=combined,
                    destination=None,
                )
                dest = {"id": body.target, "kind": "suggestion"}
                status = "merged"
        elif action in ("submit", "transfer"):
            check(f["kind"] != "fact", "仅保留文档事实的建议可直接结束")
            check(
                not stale(evidence_index(con, domain), citations),
                "证据已变化，请在草稿中更新快照",
                409,
            )
            resource = resources(con, domain)
            _, current = prepare(con, domain, Fields(**f), resource, resource["base"])
            check(current == basis, "建模依据的版本已变化，请重新核对草稿", 409)
            try:
                validate_fields(con, domain, f, basis, citations)
                if action == "submit":
                    for other in log.latest(con, domain, "suggestion"):
                        check(
                            other["status"] != "submitted"
                            or signature(f) != signature(other["fields"]),
                            "同一建议正在审核，请合并或关联已有项",
                            409,
                        )
                    status = "submitted"
                else:
                    dest = handoff(con, domain, key, actor, f, basis)
                    status = "transferred"
            except ValidationError as e:
                raise HTTPException(422, "建模字段无效，请检查长度和必填项") from e
        else:
            status = {
                "reject": "rejected",
                "reopen": "draft",
                "return": "draft",
                "close": "closed",
            }[action]
        return log.append(
            con,
            domain,
            "suggestion",
            key,
            body.revision,
            body.expert,
            action,
            body.note,
            status=status,
            fields=f,
            basis=basis,
            citations=citations,
            destination=dest,
        )
