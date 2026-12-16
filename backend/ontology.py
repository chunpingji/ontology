"""Domain ontology views, reviewed modelling changes and reproducible task snapshots."""

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictInt

from . import semantic
from .store import database, now, pack, uid
from .store import snapshot as lexicon
from .type_api import reviewer

router = APIRouter(prefix="/api/domains/{domain}/ontology")


class Predicate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    definition: str = Field(min_length=1, max_length=1500)
    id: str = ""
    base: int = 0
    subject_type: str = ""
    object_type: str = ""
    inverse_id: str | None = None
    zh: list[str] = Field(default_factory=list)
    en: list[str] = Field(default_factory=list)
    enabled: bool = True
    note: str = Field(default="", max_length=1000)


DataType = Literal["string", "integer", "decimal", "boolean", "date"]


class DataProperty(BaseModel):
    class_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=80)
    definition: str = Field(min_length=1, max_length=1500)
    datatype: DataType
    unit: str = Field(default="", max_length=50)
    minimum: str = Field(default="", max_length=64)
    maximum: str = Field(default="", max_length=64)
    allowed_values: list[str] = Field(default_factory=list, max_items=100)
    min_count: StrictInt = 0
    max_count: StrictInt | None = None
    id: str = ""
    base: int = 0
    enabled: bool = True
    note: str = Field(default="", max_length=1000)

    class Config:
        extra = "forbid"


class Binding(BaseModel):
    library: str
    library_version: str
    concept: str
    link: Literal["class", "subclass", "instance", "type_only", "resource", "none"]
    class_id: str = ""
    resource_id: str = Field(default="", max_length=300)
    base: int = 0
    note: str = Field(default="", max_length=1000)


class Decision(BaseModel):
    action: Literal["approve", "reject", "publish"]
    expert: str
    note: str = Field(default="", max_length=1000)


def language(value):
    return "zh" if re.search(r"[\u3400-\u9fff]", value) else "en"


def add_expression(record, value, lang):
    if not any(
        semantic.normalize(v) == semantic.normalize(value)
        for v in record["expressions"]
    ):
        record["expressions"].append(value)
        record[lang].append(value)


def published_resources(con, domain):
    """All resources share the domain publication sequence, but have distinct indexes."""
    version = 0
    predicates, links, attributes = {}, {}, {}
    for row in con.execute(
        """SELECT proposal,version FROM predicate_feedback WHERE domain=? AND status='published'
           UNION ALL
           SELECT proposal,version FROM ontology_changes WHERE domain=? AND status='published'
           ORDER BY version""",
        (domain, domain),
    ):
        version = row["version"]
        p = json.loads(row["proposal"])
        if p.get("kind") == "data_property":
            attributes[p["id"]] = {**p, "revision": version}
        else:
            apply_change(predicates, links, p, version)
    return version, predicates, links, attributes


def published(con, domain):
    # Extraction and mapping replays consume only object relations and bindings.
    return published_resources(con, domain)[:3]


def apply_change(predicates, links, p, version):
    if p.get("kind") == "binding":
        links[p["library"], p["concept"]] = {**p, "revision": version}
        return
    key = p["id"]
    if p.get("kind") == "predicate" or key not in predicates:
        record = {
            "id": key,
            "name": p["name"],
            "definition": p.get("definition", ""),
            "subject_type": p["subject_type"],
            "object_type": p["object_type"],
            "inverse_id": p.get("inverse_id", ""),
            "enabled": p.get("enabled", True),
            "zh": [],
            "en": [],
            "expressions": [],
        }
        predicates[key] = record
        for lang in ("zh", "en"):
            for text in p.get(lang, []):
                add_expression(record, text, lang)
        add_expression(record, p["name"], language(p["name"]))
    record = predicates[key]
    if "raw" in p:
        add_expression(record, p["raw"], language(p["raw"]))
    record["revision"] = version


def catalogue(con, domain, *, enabled_only=False):
    version, predicates, _ = published(con, domain)
    return {
        "version": version,
        "predicates": [
            p for p in predicates.values() if p["enabled"] or not enabled_only
        ],
    }


def class_view(types):
    return [
        semantic.summary(t, types) for t in types.values() if t["status"] == "active"
    ]


def attribute_view(types, attributes):
    """Follow merged class IDs in the current view without rewriting review snapshots."""
    result = []
    for p in attributes.values():
        owner = semantic.resolve(types, p["class_id"])
        if owner and owner["status"] == "active" and owner["id"] != p["class_id"]:
            p = {**p, "original_class_id": p["class_id"], "class_id": owner["id"]}
        result.append(p)
    return result


def pin(con, domain, library, records, use_predicates, use_bindings):
    return pin_configuration(
        semantic.all_types(con, domain),
        semantic.revision(con, domain),
        library,
        records,
        use_predicates,
        use_bindings,
        *published(con, domain),
    )


def pin_configuration(
    types,
    class_revision,
    library,
    records,
    use_predicates,
    use_bindings,
    version,
    predicates,
    links,
):
    classes = class_view(types)
    ids = {r["id"] for r in records}

    def active(key):
        item = semantic.resolve(types, key)
        return item["id"] if item and item["status"] == "active" else ""

    bindings = {}
    if use_bindings:
        for (lib, key), p in links.items():
            if lib != library or key not in ids or p["link"] == "none":
                continue
            cls = active(p["class_id"])
            bindings[key] = {
                "link": p["link"],
                "resource_id": p["resource_id"],
                "class_id": cls,
                "class_name": types[cls]["name"] if cls else "",
                "revision": p["revision"],
                "needs_review": bool(p["class_id"] and not cls),
            }
    selected = []
    if use_predicates:
        for original in predicates.values():
            p = dict(original)
            if not p["enabled"]:
                continue
            for side in ("subject_type", "object_type"):
                if p[side]:
                    resolved = active(p[side])
                    if resolved:
                        p[side] = resolved
                    else:
                        p["inactive_type"] = True
            selected.append(p)
    return {
        "schema": 1,
        "version": version if use_predicates else None,
        "predicates": selected,
        "bindings": bindings,
        "binding_version": version if use_bindings else None,
        "class_revision": class_revision,
        "ancestors": {c["id"]: [a["id"] for a in c["ancestors"]] for c in classes},
    }


def library_info(con, domain, library):
    row = con.execute(
        "SELECT version FROM libraries WHERE domain=? AND id=?", (domain, library)
    ).fetchone()
    if not row:
        raise HTTPException(422, "请选择当前领域的词库")
    return row[0]


@router.get("")
def index(domain: str, library: str = ""):
    with database() as con:
        types = semantic.all_types(con, domain)
        version, predicates, links, attributes = published_resources(con, domain)
        current = library_info(con, domain, library) if library else None
        entries = []
        for row in con.execute(
            """SELECT * FROM ontology_changes WHERE domain=? ORDER BY rowid DESC""",
            (domain,),
        ):
            entry = dict(row)
            entry["proposal"] = json.loads(entry["proposal"])
            if entry["returned"]:
                entry["returned"] = json.loads(entry["returned"])
            entries.append(entry)
        return {
            "classes": class_view(types),
            "class_revision": semantic.revision(con, domain),
            "version": version,
            "predicates": list(predicates.values()),
            "data_properties": attribute_view(types, attributes),
            "library_version": current,
            "bindings": [p for (lib, _), p in links.items() if lib == library],
            "changes": entries,
        }


def validate_class(types, key):
    if key and types.get(key, {}).get("status") != "active":
        raise HTTPException(422, "只能引用本领域已生效的类")


def validate_attribute(types, attributes, p):
    old = attributes.get(p["id"])
    if (old or {}).get("revision", 0) != p["base"]:
        raise HTTPException(409, "数据属性已变更，请刷新后重新提交")
    if p["enabled"] or not old or p["class_id"] != old["class_id"]:
        validate_class(types, p["class_id"])
    if not p["name"] or not p["definition"] or not p["class_id"]:
        raise HTTPException(422, "请填写属性名称、所属类和定义")
    if p["min_count"] < 0 or (
        p["max_count"] is not None and p["max_count"] < max(1, p["min_count"])
    ):
        raise HTTPException(
            422, "最少取值数不能为负，最多取值数须为正且不小于最少取值数"
        )
    values = p["allowed_values"]
    if values and p["datatype"] != "string":
        raise HTTPException(422, "仅字符串属性支持枚举")
    if any(not v or len(v) > 160 for v in values) or len(set(values)) != len(values):
        raise HTTPException(422, "枚举项不能为空或重复，每项最多 160 个字符")
    if p["unit"] or p["minimum"] or p["maximum"]:
        if p["datatype"] not in ("integer", "decimal"):
            raise HTTPException(422, "单位和数值范围仅适用于整数或小数")
        bounds = []
        for value in (p["minimum"], p["maximum"]):
            if not value:
                continue
            try:
                number = Decimal(value)
            except InvalidOperation:
                raise HTTPException(422, "请填写有效的数值范围")
            if not number.is_finite() or (
                p["datatype"] == "integer" and number != number.to_integral_value()
            ):
                raise HTTPException(422, "数值范围与数据类型不符")
            bounds.append(number)
        if len(bounds) == 2 and bounds[0] > bounds[1]:
            raise HTTPException(422, "下限不能大于上限")
    if any(
        a["id"] != p["id"]
        and a["class_id"] == p["class_id"]
        and semantic.normalize(a["name"]) == semantic.normalize(p["name"])
        for a in attribute_view(types, attributes)
    ):
        raise HTTPException(409, "该类已有同名数据属性，请修订已有属性")
    if old and all(old[k] == v for k, v in p.items() if k not in ("note", "base")):
        raise HTTPException(409, "与已发布的数据属性一致")


def validate_inverse(predicates, p):
    inverse_id = p.get("inverse_id")
    if inverse_id:
        other = predicates.get(inverse_id)
        if not other or not other["enabled"] or inverse_id == p["id"]:
            raise HTTPException(422, "请选择本领域其他已启用的对象属性作为逆属性")
        if (other["subject_type"], other["object_type"]) != (
            p["object_type"],
            p["subject_type"],
        ):
            raise HTTPException(422, "逆属性的主宾类型须与当前方向相反")
        if other.get("inverse_id"):
            raise HTTPException(409, "目标已声明逆属性，请核对已有关系")
    for other in predicates.values():
        if not other["enabled"] or other["id"] == p["id"]:
            continue
        target = other.get("inverse_id")
        if inverse_id and target == inverse_id:
            raise HTTPException(409, "目标已与其他对象属性配对")
        if target == p["id"] and (
            inverse_id
            or not p["enabled"]
            or other["subject_type"] != p["object_type"]
            or other["object_type"] != p["subject_type"]
        ):
            raise HTTPException(409, "请先在「" + other["name"] + "」中解除逆属性关联")


def validate(con, domain, p):
    types = semantic.all_types(con, domain)
    version, predicates, links, attributes = published_resources(con, domain)
    if p["kind"] == "data_property":
        validate_attribute(types, attributes, p)
    elif p["kind"] == "predicate":
        old = predicates.get(p["id"])
        if (old or {}).get("revision", 0) != p["base"]:
            raise HTTPException(409, "谓词已变更，请根据最新版本重新提交")
        if p["enabled"]:
            validate_class(types, p["subject_type"])
            validate_class(types, p["object_type"])
        p.setdefault("inverse_id", "")
        validate_inverse(predicates, p)
        if any(
            other["id"] != p["id"]
            and semantic.normalize(other["name"]) == semantic.normalize(p["name"])
            for other in predicates.values()
        ):
            raise HTTPException(409, "已有同名谓词，请编辑已有谓词")
        if old and all(
            old[k] == p[k]
            for k in (
                "name",
                "definition",
                "subject_type",
                "object_type",
                "inverse_id",
                "enabled",
                "zh",
                "en",
            )
        ):
            raise HTTPException(409, "与已发布内容一致")
    else:
        lib = p["library"]
        current = library_info(con, domain, lib)
        if p["library_version"] != current:
            raise HTTPException(409, "词库版本已变化，请重新核对概念")
        concept = next(
            (c for c in lexicon(con, lib, current) if c["id"] == p["concept"]), None
        )
        if not concept:
            raise HTTPException(422, "仅可映射本词库当前发布版本中的概念")
        p["concept_name"] = concept["name"]
        old = links.get((lib, p["concept"]))
        if (old or {}).get("revision", 0) != p["base"]:
            raise HTTPException(409, "概念映射已更新，请刷新后重新提交")
        validate_class(types, p["class_id"])
        if p["link"] == "none" and (not old or old["link"] == "none"):
            raise HTTPException(409, "没有可解除的映射")
        if old and all(old[k] == p[k] for k in ("link", "resource_id", "class_id")):
            raise HTTPException(409, "与已发布映射一致")
    return version


def check_new_name(con, domain, name):
    for row in con.execute(
        """SELECT proposal FROM predicate_feedback WHERE domain=? AND status IN ('pending','approved')
           UNION ALL SELECT proposal FROM ontology_changes WHERE domain=? AND status IN ('pending','approved')""",
        (domain, domain),
    ):
        proposal = json.loads(row[0])
        if (
            proposal.get("kind") not in ("binding", "data_property")
            and not proposal.get("target")
            and semantic.normalize(proposal["name"]) == semantic.normalize(name)
        ):
            raise HTTPException(409, "已有同名待审谓词，请关联已有变更")


def enqueue(con, domain, resource, p):
    validate(con, domain, p)
    if con.execute(
        """SELECT 1 FROM ontology_changes WHERE domain=? AND resource=?
                        AND status IN ('pending','approved')""",
        (domain, resource),
    ).fetchone():
        raise HTTPException(409, "该项已有待审核或待发布的变更")
    key = uid("OC")
    con.execute(
        """INSERT INTO ontology_changes(id,domain,resource,proposal,created,status)
                   VALUES(?,?,?,?,?,'pending')""",
        (key, domain, resource, pack(p), now()),
    )
    return {"id": key, "status": "pending"}


@router.post("/predicates", status_code=201)
def propose_predicate(domain: str, body: Predicate):
    with database(True) as con:
        return submit_predicate(con, domain, body)


def submit_predicate(con, domain, body):
    _, records, _ = published(con, domain)
    if body.id and body.id not in records:
        raise HTTPException(422, "请选择本领域已有谓词")
    if not body.id and not body.enabled:
        raise HTTPException(422, "请先建立谓词")
    name = body.name.strip()
    definition = body.definition.strip()
    if not name or not definition:
        raise HTTPException(422, "请填写谓词名称和定义")
    if not body.id:
        check_new_name(con, domain, name)
    p = {
        "kind": "predicate",
        "id": body.id or uid("PR"),
        "name": name,
        "definition": definition,
        "subject_type": body.subject_type,
        "object_type": body.object_type,
        "inverse_id": (
            body.inverse_id
            if body.inverse_id is not None
            else records.get(body.id, {}).get("inverse_id", "")
        )
        if body.enabled
        else "",
        "enabled": body.enabled,
        "base": body.base,
        "zh": [],
        "en": [],
        "expressions": [],
        "note": body.note.strip(),
    }
    if len(body.zh) + len(body.en) > 100:
        raise HTTPException(422, "每个谓词最多设置 100 个表达")
    for lang, values in (("zh", body.zh), ("en", body.en)):
        for raw in values:
            value = " ".join(raw.split())
            if (
                not value
                or len(value) > 100
                or not re.search(r"[a-zA-Z\u3400-\u9fff]", value)
            ):
                raise HTTPException(422, "每个表达应含有文字，且不超过 100 个字符")
            if language(value) != lang:
                raise HTTPException(422, "请将中英文表达分别填写在对应的语言栏")
            add_expression(p, value, lang)
    add_expression(p, name, language(name))
    p.pop("expressions")
    return enqueue(con, domain, body.id or "name/" + semantic.normalize(name), p)


@router.post("/data-properties", status_code=201)
def propose_attribute(domain: str, body: DataProperty):
    with database(True) as con:
        return submit_attribute(con, domain, body)


def submit_attribute(con, domain, body):
    if body.id and body.id not in published_resources(con, domain)[3]:
        raise HTTPException(422, "请选择本领域已发布的数据属性")
    if not body.id and not body.enabled:
        raise HTTPException(422, "请先建立数据属性")
    p = body.dict()
    for k in ("name", "definition", "unit", "minimum", "maximum", "note"):
        p[k] = p[k].strip()
    p["allowed_values"] = [v.strip() for v in body.allowed_values]
    p.update(kind="data_property", id=body.id or uid("DP"))
    for row in con.execute(
        """SELECT proposal FROM ontology_changes WHERE domain=?
           AND status IN ('pending','approved') AND resource LIKE 'attribute/%'""",
        (domain,),
    ):
        other = json.loads(row[0])
        if other["class_id"] == p["class_id"] and semantic.normalize(
            other["name"]
        ) == semantic.normalize(p["name"]):
            raise HTTPException(409, "该类已有同名数据属性待处理")
    return enqueue(con, domain, "attribute/" + p["id"], p)


@router.post("/bindings", status_code=201)
def propose_binding(domain: str, body: Binding):
    with database(True) as con:
        return submit_binding(con, domain, body)


def submit_binding(con, domain, body):
    if (
        body.link in ("class", "subclass", "instance", "type_only")
        and not body.class_id
    ):
        raise HTTPException(422, "请选择映射目标类")
    resource = body.resource_id.strip()
    if body.link == "resource" and (not resource or re.search(r"\s", resource)):
        raise HTTPException(422, "请填写无空格的资源标识")
    p = {
        "kind": "binding",
        "library": body.library,
        "concept": body.concept,
        "library_version": body.library_version,
        "base": body.base,
        "link": body.link,
        "class_id": body.class_id if body.link != "none" else "",
        "resource_id": resource if body.link == "resource" else "",
        "note": body.note.strip(),
    }
    return enqueue(con, domain, "link/" + body.library + "/" + body.concept, p)


@router.post("/changes/{key}")
def decide(domain: str, key: str, body: Decision):
    with database(True) as con:
        reviewer(con, body.expert)
        row = con.execute(
            "SELECT * FROM ontology_changes WHERE id=? AND domain=?", (key, domain)
        ).fetchone()
        if not row:
            raise KeyError("未找到本领域变更")
        if row["status"] == "approved" and body.action == "reject":
            # Retain the first review if an obsolete approved change is withdrawn.
            rejection = {"actor": body.expert, "note": body.note.strip(), "time": now()}
            con.execute(
                "UPDATE ontology_changes SET status='rejected',returned=? WHERE id=?",
                (pack(rejection), key),
            )
            return {"status": "rejected"}
        if row["status"] != ("approved" if body.action == "publish" else "pending"):
            raise HTTPException(409, "状态已变化，请刷新后重试")
        if body.action != "reject":
            version = validate(con, domain, json.loads(row["proposal"]))
        if body.action == "publish":
            con.execute(
                """UPDATE ontology_changes SET publisher=?,published=?,version=?,
                           status='published' WHERE id=?""",
                (body.expert, now(), version + 1, key),
            )
            return {"status": "published", "version": version + 1}
        status = "approved" if body.action == "approve" else "rejected"
        con.execute(
            """UPDATE ontology_changes SET reviewer=?,reviewed=?,review_note=?,status=?
                       WHERE id=?""",
            (body.expert, now(), body.note.strip(), status, key),
        )
        return {"status": status}
