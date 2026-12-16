"""Read-only, fixed-assertion impact previews. No publication path is exposed here."""

from collections import Counter
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from . import model_store as log
from . import modeling, ontology, open_relations, predicates, semantic
from .fact_sources import StrictInput, fingerprint
from .graph_snapshot import graph_snapshot
from .store import database, snapshot, uid
from .type_api import check, reviewer

router = APIRouter(prefix="/api/domains/{domain}/change-sets")


class Plan(StrictInput):
    task: str
    method: Literal["all", "open_ie", "text", "ontology", "rule", "table"] = "open_ie"
    items: list[str] = Field(min_items=1, max_items=300)
    dependencies: list[tuple[str, str]] = Field(default_factory=list, max_items=1000)


class Save(StrictInput):
    expert: str
    name: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=1000)
    plan: Plan
    token: str
    id: str = ""
    revision: int = 0


class Archive(StrictInput):
    expert: str
    revision: int
    note: str = Field(min_length=1, max_length=1000)


def references(con, domain, items):
    selected = set(items)
    suggestions = [
        s
        for s in log.latest(con, domain, "suggestion")
        if s["status"] == "transferred" and s["destination"]["id"] in selected
    ]
    idx = modeling.evidence_index(con, domain) if suggestions else {}
    return [
        {
            "id": s["id"],
            "target": s["destination"]["id"],
            "revision": s["revision"],
            "stale": modeling.stale(idx, s["citations"]),
            "support": modeling.summary(s)["support"],
            "evidence": [idx.get(c["id"], {}).get("token") for c in s["citations"]],
        }
        for s in suggestions
    ]


def inspect(con, domain, plan, current, types, all_changes):
    ids = plan.items
    check(len(ids) == len(set(ids)), "变更项重复")
    check(all(k in all_changes for k in ids), "变更项不存在或来自其他领域", 404)
    check(
        all(all_changes[k]["kind"] != "data_property" for k in ids),
        "数据属性不参与关系映射试算，请在本体类详情核对",
    )
    errors = []
    warnings = []
    deps = {k: set() for k in ids}
    for item, required in plan.dependencies:
        check(item in deps and required in all_changes, "依赖项不属于本领域或所选范围")
        check(
            all_changes[required]["kind"] != "data_property",
            "数据属性不参与关系映射试算",
        )
        if required in deps:
            deps[item].add(required)
        elif all_changes[required]["status"] != "published":
            errors.append(f"{item} 缺少前置变更 {required}")
    try:
        order = list(TopologicalSorter(deps).static_order())
    except CycleError:
        order = ids
        errors.append("变更项间存在循环依赖")
    seen = {}
    names = {}
    rows = []
    catalog = {"version": current[0], "predicates": list(current[1].values())}
    for k in order:
        row = all_changes[k]
        p = row["proposal"]
        binding = row["kind"] == "binding"
        resource = (p["library"], p["concept"]) if binding else p["id"]
        if resource in seen:
            errors.append(f"{k} 和 {seen[resource]} 修改同一资源，请先合并方案")
        seen[resource] = k
        if not binding:
            label = semantic.normalize(p["name"])
            if label in names and names[label] != p["id"]:
                errors.append("重复谓词名称 " + p["name"])
            names[label] = p["id"]
        if row["status"] not in ("pending", "approved"):
            errors.append(k + " 已发布或被退回，请重新选择")
        try:
            if row["source"] == "model":
                ontology.validate(con, domain, deepcopy(p))
            else:
                predicates.validate(p, catalog, types)
        except HTTPException as e:
            errors.append(k + " · " + str(e.detail))
        if binding and p["link"] == "class":
            warnings.append(
                p["concept_name"] + " 声明与目标类含义一致，请核对是否只需类型核验"
            )
        required_types = [
            v
            for v in (p.get("subject_type"), p.get("object_type"), p.get("class_id"))
            if v
        ]
        rows.append(
            {
                **row,
                "requires": sorted(deps[k]),
                "types": [
                    {
                        "id": i,
                        "name": types.get(i, {}).get("name", i),
                        "revision": types.get(i, {}).get("revision"),
                    }
                    for i in required_types
                ],
            }
        )
    return rows, errors, warnings


def mapped(row, nodes, config):
    r = {"raw_predicate": row["raw_predicate"]}
    ends = {}
    for side in ("subject", "object"):
        node = dict(nodes[row[side]])
        node.pop("ontology_binding", None)
        node.pop("class_binding", None)
        for key, field in [
            (node["id"], "ontology_binding"),
            (node.get("class_concept"), "class_binding"),
        ]:
            if key in config["bindings"]:
                node[field] = config["bindings"][key]
        ends[side] = node
        r[side] = side
    diagnostics = []
    open_relations.map_predicate(r, ends, config, diagnostics=diagnostics)
    return {
        "status": r["mapping_status"],
        "id": r["ontology_predicate"],
        "name": r.get("ontology_predicate_name"),
        "reason": r.get("mapping_reason", ""),
        "details": diagnostics if r["mapping_status"] != "mapped" else [],
    }


def compare(before, after):
    if before["id"] and after["id"] and before["id"] != after["id"]:
        return "switched"
    if not before["id"] and after["id"]:
        return "added"
    if before["id"] and not after["id"]:
        return "lost"
    if before["status"] != after["status"] or before["reason"] != after["reason"]:
        return "review" if after["status"] == "needs_review" else "cleared"
    return "same"


def site(row):
    if row.get("predicate_start") is not None and row.get("predicate_end") is not None:
        return (row["evidence"], row["predicate_start"], row["predicate_end"])
    if row.get("predicate_evidence"):
        return tuple(row["predicate_evidence"])
    return None


def replay(g, method, rows, configuration):
    nodes = {n["id"]: n for n in g["nodes"]}
    before = configuration([])
    after = configuration(rows)
    selected = [
        r
        for r in g["relations"]
        if method == "all"
        or r.get("extraction_method") == method
        or (method == "text" and r.get("predicate_source") == "text")
    ]
    eligible = [
        r
        for r in selected
        if r.get("raw_predicate") and r.get("predicate_source") != "structure"
    ]
    results = []
    for r in eligible:
        one = mapped(r, nodes, before)
        two = mapped(r, nodes, after)
        results.append(
            {
                "id": r["id"],
                "evidence": r["evidence"],
                "method": r.get("extraction_method"),
                "position": site(r),
                "triple": [
                    nodes[r["subject"]]["name"],
                    r["raw_predicate"],
                    nodes[r["object"]]["name"],
                ],
                "polarity": r.get("polarity"),
                "modality": r.get("modality"),
                "original": {
                    "status": r.get("mapping_status", "unmapped"),
                    "name": r.get("ontology_predicate_name"),
                    "id": r.get("ontology_predicate"),
                },
                "before": one,
                "after": two,
                "change": compare(one, two),
                "causes": [],
            }
        )
    # Remove exactly one change at a time to measure its effect on the joint result.
    effects = {}
    for row in rows:
        alt = configuration([x for x in rows if x["id"] != row["id"]])
        changed = []
        for r, item in zip(eligible, results):
            outcome = mapped(r, nodes, alt)
            if compare(outcome, item["after"]) != "same":
                item["causes"].append(
                    {"id": row["id"], "name": row["name"], "without": outcome}
                )
                changed.append(item)
        effects[row["id"]] = {
            "rows": len(changed),
            "mapped": sum(i["after"]["status"] == "mapped" for i in changed),
            "positions": len({i["position"] for i in changed if i["position"]}),
        }

    def counts(stage):
        return {
            **Counter(r[stage]["status"] for r in results),
            "mapped_positions": len(
                {
                    r["position"]
                    for r in results
                    if r["position"] and r[stage]["status"] == "mapped"
                }
            ),
        }

    return {
        "rows": results,
        "effects": effects,
        "total": len(selected),
        "skipped": len(selected) - len(eligible),
        "original": counts("original"),
        "before": counts("before"),
        "after": counts("after"),
        "delta": Counter(i["change"] for i in results),
    }


def preview(con, domain, plan):
    t = con.execute(
        """SELECT t.library,t.version FROM tasks t JOIN libraries l ON l.id=t.library
        WHERE t.id=? AND t.kind='graph' AND t.status='complete' AND l.domain=?""",
        (plan.task, domain),
    ).fetchone()
    check(t, "请选择本领域已完成的图谱任务", 404)
    graph = graph_snapshot(con, plan.task)
    types = semantic.all_types(con, domain)
    current = ontology.published(con, domain)
    versions = log.versions(con, domain)
    records = snapshot(con, t["library"], t["version"])
    all_changes = log.changes(con, domain)
    rows, errors, warnings = inspect(con, domain, plan, current, types, all_changes)
    sources = references(con, domain, plan.items)
    for ref in sources:
        if ref["stale"]:
            errors.append(ref["id"] + " 引用的证据已变化，需重新核对")
        elif not ref["support"]:
            warnings.append(ref["id"] + " 暂无已确认的肯定支持证据")
    if t["version"] != versions["libraries"][t["library"]]:
        warnings.append("任务词库版本与当前版本不同，固定原任务节点进行试算")
    for r in rows:
        if r["kind"] == "binding" and r["proposal"]["library"] != t["library"]:
            warnings.append(r["name"] + " 属于其他词库，在本任务中无效")

    def configuration(changes):
        version, preds, links = deepcopy(current)
        for c in changes:
            ontology.apply_change(preds, links, c["proposal"], version + 1)
        config = ontology.pin_configuration(
            types,
            versions["classes"],
            t["library"],
            records,
            True,
            True,
            version,
            preds,
            links,
        )
        config["class_names"] = {k: t["name"] for k, t in types.items()}
        return config

    meta = {
        "plan": plan.dict(),
        "versions": versions,
        "graph": fingerprint(graph),
        "library": t["library"],
        "library_version": t["version"],
        "task_version": graph["config"].get("ontology_version"),
        "task_classes": graph["config"].get("class_revision"),
        "pipeline": graph["config"].get("pipeline_version"),
        "changes": rows,
        "sources": sources,
        "errors": errors,
        "warnings": warnings,
        "pending": sum(r["status"] == "pending" for r in rows),
    }
    return {
        **meta,
        "token": fingerprint(meta),
        "impact": None if errors else replay(graph, plan.method, rows, configuration),
    }


@router.get("")
def index(domain: str):
    with database() as con:
        semantic.all_types(con, domain)
        items = [
            c
            for c in log.changes(con, domain).values()
            if c["status"] in ("pending", "approved") and c["kind"] != "data_property"
        ]
        tasks = [
            dict(t)
            for t in con.execute(
                """SELECT t.id,t.name,t.library,t.version FROM tasks t
         JOIN libraries l ON l.id=t.library WHERE t.kind='graph' AND t.status='complete' AND l.domain=? ORDER BY t.seq DESC""",
                (domain,),
            )
        ]
        sets = [
            {k: v for k, v in s.items() if k != "report"}
            for s in log.latest(con, domain, "set")
        ]
        return {
            "items": items,
            "tasks": tasks,
            "sets": sets,
            "versions": log.versions(con, domain),
        }


@router.post("/preview")
def simulate(domain: str, body: Plan):
    with database() as con:
        return preview(con, domain, body)


@router.post("")
def save(domain: str, body: Save):
    with database(True) as con:
        reviewer(con, body.expert)
        check(body.name.strip(), "请填写变更集名称")
        if body.id:
            old = log.current(con, domain, "set", body.id, body.revision)
            check(old["status"] == "draft", "变更集已归档", 409)
        else:
            check(body.revision == 0, "新变更集修订号必须为 0")
        report = preview(con, domain, body.plan)
        check(
            body.token == report["token"], "预览依据或审核状态已变化，请重新试算", 409
        )
        check(not report["errors"], "请先处理依赖或版本冲突", 409)
        return log.append(
            con,
            domain,
            "set",
            body.id or uid("CS"),
            body.revision,
            body.expert,
            "save",
            body.note,
            name=body.name.strip(),
            status="draft",
            plan=body.plan.dict(),
            report=report,
        )


@router.get("/{key}")
def detail(domain: str, key: str, revision: int = 0):
    with database() as con:
        events = log.history(con, domain, "set", key)
        record = next(
            (r for r in events if not revision or r["revision"] == revision), None
        )
        check(record, "未找到该领域的变更集修订", 404)
        fresh = preview(con, domain, Plan(**record["plan"]))
        return {
            **record,
            "stale": record["report"]["token"] != fresh["token"],
            "current_errors": fresh["errors"],
            "history": [
                {k: r[k] for k in ("revision", "action", "actor", "created", "note")}
                for r in events
            ],
        }


@router.post("/{key}/archive")
def archive(domain: str, key: str, body: Archive):
    with database(True) as con:
        reviewer(con, body.expert)
        record = log.current(con, domain, "set", key, body.revision)
        check(
            record["status"] == "draft" and body.note.strip(),
            "请填写归档理由，已归档记录不可修改",
            409,
        )
        return log.append(
            con,
            domain,
            "set",
            key,
            body.revision,
            body.expert,
            "archive",
            body.note,
            name=record["name"],
            status="archived",
            plan=record["plan"],
            report=record["report"],
        )
