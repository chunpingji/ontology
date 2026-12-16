"""Domain evidence identity is independent of the task, extractor and reviewer."""

import unicodedata
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from .fact_sources import StrictInput, fingerprint, read_facts
from .store import now, pack
from .type_api import check

APPROVED = {"confirmed", "corrected"}


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def evidence_key(row):
    value = row["statement"]
    triple = [value[k] for k in ("subject", "predicate", "object")]
    context = [
        sorted(fingerprint(s) for s in value[k]) for k in ("qualifiers", "conditions")
    ]
    # Structural and legacy labels cannot stand in for actual predicate occurrences.
    anchor = [
        row["digest"] or row["document"],
        row["unit"],
        row["kind"] if not row["located"] else "quote",
    ]
    return fingerprint([anchor, triple, value["polarity"], value["modality"], context])


def position(row):
    p = row["statement"]["predicate"]
    if row["located"]:
        return (row["digest"] or row["document"], p["unit"], p["start"], p["end"])
    return None


def default_group(rows):
    mapped = {
        r["ontology"]: r["ontology_name"]
        for r in rows
        if r["mapping"] == "mapped" and r["ontology"]
    }
    if len(mapped) == 1:
        key, label = next(iter(mapped.items()))
        return "ontology:" + key, label or key
    r = rows[0]
    text = r["statement"]["predicate"]["text"]
    kind = "raw" if r["located"] else r["kind"]
    return kind + ":" + fingerprint(normalize(text)), text or "谓词缺失"


def assemble(con, domain):
    annotations = {
        r["evidence"]: r
        for r in con.execute(
            """SELECT a.* FROM fact_annotations a WHERE a.domain=? AND a.revision=(
             SELECT MAX(revision) FROM fact_annotations WHERE domain=a.domain AND evidence=a.evidence)""",
            (domain,),
        )
    }
    unique = defaultdict(list)
    claims = defaultdict(set)
    for row in read_facts(con, domain):
        value = row["statement"]
        key = evidence_key(row)
        row["evidence_id"] = key
        unique[key].append(row)
        # Reversed roles or opposite polarity at exactly the same evidence are disagreements,
        # even if the current scope only shows one of the tasks.
        endpoints = tuple(fingerprint(value[k]) for k in ("subject", "object"))
        row["claim"] = (position(row), tuple(sorted(endpoints)))
        if row["status"] in APPROVED and position(row):
            claims[row["claim"]].add((endpoints, value["polarity"], value["modality"]))
    for key, rows in unique.items():
        a = annotations.get(key)
        revision = a["revision"] if a else 0
        group, label = default_group(rows)
        if a and a["group_key"]:
            group, label = a["group_key"], a["group_name"]
        states = {r["status"] for r in rows}
        conflict = bool(
            states & APPROVED
            and "rejected" in states
            or len(claims[rows[0]["claim"]]) > 1
        )
        mappings = {r["ontology"] for r in rows if r["mapping"] == "mapped"}
        if len(mappings) > 1 and not (a and a["group_key"]):
            conflict = True
        refs = [[r["id"], r["revision"]] for r in rows]
        yield {
            "id": key,
            "group": group,
            "name": label,
            "manual": bool(a and a["group_key"]),
            "revision": revision,
            "token": fingerprint([refs, revision, conflict]),
            "sources": refs,
            "role": a["role"] if a else "auto",
            "note": a["note"] if a else "",
            "actor": a["actor"] if a else "",
            "conflict": conflict,
            "rows": rows,
        }


def classification(item, rows):
    states = {r["status"] for r in rows}
    if item["conflict"] or item["role"] == "dispute":
        return "dispute"
    if not states & APPROVED and "rejected" not in states:
        return "unreviewed"
    if item["role"] == "counter":
        return "counter"
    if not states & APPROVED:
        return "rejected"
    value = rows[0]["statement"]
    if (
        item["role"] == "neutral"
        or not rows[0]["located"]
        or value["polarity"] != "肯定"
        or value["modality"] not in ("陈述", "表格陈述")
        or value["conditions"]
    ):
        return "context"
    return "support"


def count(items):
    rows = [r for item in items for r in item["rows"]]
    support = [item["rows"][0] for item in items if item["classification"] == "support"]
    counter = [item["rows"][0] for item in items if item["classification"] == "counter"]
    return {
        "rows": len(rows),
        "distinct": len(items),
        "positions": len({position(r) for r in rows if r["located"]}),
        "documents": len({r["digest"] or r["document"] for r in rows}),
        "families": len({r["asset"] or r["digest"] or r["document"] for r in rows}),
        "tasks": len({r["task"] for r in rows}),
        "support_positions": len({position(r) for r in support}),
        "support_documents": len({r["digest"] or r["document"] for r in support}),
        "support_families": len(
            {r["asset"] or r["digest"] or r["document"] for r in support}
        ),
        "counter_positions": len({position(r) for r in counter if r["located"]}),
        "counter_documents": len({r["digest"] or r["document"] for r in counter}),
        "counter_families": len(
            {r["asset"] or r["digest"] or r["document"] for r in counter}
        ),
        "classifications": Counter(i["classification"] for i in items),
        "statuses": Counter(r["status"] for r in rows),
        "methods": Counter(r["method"] for r in rows),
        "mappings": Counter(r["mapping"] for r in rows),
        "types": Counter(
            " → ".join(r["entities"][k]["type"] for k in ("subject", "object"))
            for r in rows
        ),
        "expressions": Counter(
            item["rows"][0]["statement"]["predicate"]["text"]
            for item in items
            if item["rows"][0]["located"]
        ),
        "contexts": Counter(
            i["rows"][0]["statement"]["polarity"]
            + " · "
            + i["rows"][0]["statement"]["modality"]
            for i in items
        ),
    }


def public(row):
    return {
        k: v for k, v in row.items() if k not in ("quotes", "raw", "claim", "original")
    }


def board(con, domain, filters, q, conclusion=""):
    groups = defaultdict(list)
    options = {
        key: {}
        for key in (
            "task",
            "library",
            "corpus_version",
            "method",
            "source",
            "status",
            "mapping",
        )
    }
    labels = {}
    visible = []
    conclusions = {}
    # Empty result sets can still be eligible for authorized P1 imports.
    for r in con.execute(
        """SELECT t.id,t.library FROM tasks t JOIN libraries l ON l.id=t.library
           WHERE l.domain=? AND t.kind='graph' AND EXISTS(
               SELECT 1 FROM task_docs td WHERE td.task=t.id AND td.status='complete' AND td.graph IS NOT NULL)
           ORDER BY t.seq DESC""",
        (domain,),
    ):
        options["task"][r["id"]] = r["id"]
        options["library"][r["library"]] = r["library"]
    for item in assemble(con, domain):
        labels.setdefault(item["group"], item["name"])
        selected = []
        for r in item["rows"]:
            for k, values in options.items():
                if r[k]:
                    values[r[k]] = r["name"] if k == "corpus_version" else r[k]
            if any(val and val != r[key] for key, val in filters.items()):
                continue
            searchable = [
                item["name"],
                r["label"],
                r["ontology_name"],
                r["ref"],
                r["unit"],
                r["reason"],
                r["name"],
                r.get("note"),
                item["note"],
            ]
            searchable.extend(
                r["statement"][k]["text"] for k in ("subject", "predicate", "object")
            )
            searchable.extend(r["entities"][k]["type"] for k in ("subject", "object"))
            if q and not any(normalize(q) in normalize(s) for s in searchable if s):
                continue
            selected.append(r)
        if not selected:
            continue
        item["total_rows"] = len(item["rows"])
        item["rows"] = selected
        item["classification"] = classification(item, selected)
        result_key = item["classification"]
        conclusions[result_key] = result_key
        if conclusion and result_key != conclusion:
            continue
        visible.append(item)
        groups[item["group"]].append(item)
    result = []
    for key, items in groups.items():
        stats = count(items)
        result.append(
            {
                "id": key,
                "name": labels[key],
                "stats": stats,
                "evidence": [i["id"] for i in items],
            }
        )
    result.sort(
        key=lambda g: (-g["stats"]["positions"], -g["stats"]["distinct"], g["name"])
    )
    summary = count(visible)
    facts = [public(r) for i in visible for r in i["rows"]]
    evidence = [
        {
            **{k: v for k, v in i.items() if k not in ("rows", "sources")},
            "rows": [r["id"] for r in i["rows"]],
        }
        for i in visible
    ]
    return {
        "domain": domain,
        "stats": summary,
        "groups": result,
        "options": {**options, "conclusion": conclusions},
        "labels": labels,
        "items": facts,
        "evidence": evidence,
    }


class Selection(StrictInput):
    id: str
    token: str


class Annotation(StrictInput):
    expert: str
    items: list[Selection] = Field(min_items=1, max_items=5000)
    action: Literal["move", "reset", "role"]
    target: str = ""
    name: str = Field(default="", max_length=100)
    role: Literal["auto", "counter", "dispute", "neutral"] = "auto"
    note: str = Field(min_length=1, max_length=1000)


def annotate(con, domain, body):
    check(body.note.strip(), "请填写归组或标注依据")
    entries = {i["id"]: i for i in assemble(con, domain)}
    check(len({s.id for s in body.items}) == len(body.items), "证据不可重复")
    labels = {i["group"]: i["name"] for i in entries.values()}
    target = label = None
    if body.action == "move":
        check(
            bool(body.target) != bool(body.name.strip()), "请指定已有组或填写新义项名称"
        )
        if body.target:
            check(body.target in labels, "目标组已变化，请刷新", 409)
            target, label = body.target, labels[body.target]
        else:
            label = body.name.strip()
            target = "sense:" + fingerprint(normalize(label))
            check(target not in labels, "该义项已存在，请选择并入已有组", 409)
    for s in body.items:
        item = entries.get(s.id)
        check(
            item and s.token == item["token"],
            "证据或审核状态已变化，请刷新后重新核对",
            409,
        )
        if body.action == "role":
            if body.role == "counter":
                check(
                    any(r["status"] != "unreviewed" for r in item["rows"]),
                    "标记反例前请先审核对应文档事实",
                )
            target, label = (
                (item["group"], item["name"]) if item["manual"] else (None, None)
            )
            role = body.role
        else:
            # Moving to a different sense requires reassessing counterexamples.
            role = "auto"
        con.execute(
            "INSERT INTO fact_annotations VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                domain,
                s.id,
                item["revision"] + 1,
                body.expert,
                now(),
                body.note.strip(),
                target,
                label,
                role,
                pack(item["sources"]),
            ),
        )
    return {"count": len(body.items), "target": target}
