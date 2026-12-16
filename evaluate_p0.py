"""Offline veterinary P0 comparison. Never publishes or edits workbench data."""

import argparse
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

from backend import link_quality, nlp, ontology, semantic
from backend.documents import ROOT, SAMPLE, Unit, digest, read_units
from evaluate_relations import EXAMPLES, fraction, read_jsonl, score

BASELINE = "d400aa6c92273fcffeeb4c7e7012cc0c207d69fa0b0d3decc6bde496e8652d99"
WORK = ROOT / ".workbench"


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def pilot_model(config, records):
    """Build an ephemeral model from a named fixture, never from pending proposals."""
    plan = load(EXAMPLES / "vet-pilot.json")
    types = {
        t["name"]: t["id"]
        for t in config["type_catalog"].values()
        if t["status"] == "active"
    }
    result = dict(
        config["ontology"], predicates=[], bindings={}, version=1, binding_version=1
    )
    for spec in plan["predicates"]:
        p = dict(spec, expressions=[], zh=[], en=[])
        for side in ("subject_type", "object_type"):
            if p[side]:
                p[side] = types[p[side]]
        for lang in ("zh", "en"):
            for phrase in spec[lang]:
                ontology.add_expression(p, phrase, lang)
        ontology.add_expression(p, spec["name"], "zh")
        result["predicates"].append(p)
    for category, kind in (("classes", "class"), ("instances", "instance")):
        for cls, names in plan[category].items():
            for name in names:
                [concept] = [r["id"] for r in records if r["name"] == name]
                result["bindings"][concept] = {
                    "link": kind,
                    "class_id": types[cls],
                    "class_name": cls,
                    "revision": 1,
                    "resource_id": "",
                    "needs_review": False,
                }
    return result


def labels():
    data = [
        r
        for f in ("relations-baseline.jsonl", "relations-p0.jsonl")
        for r in read_jsonl(EXAMPLES / f)
        if r["source"] == "sample"
    ]
    # Mapping expectations belong to the annotations, not to the model under test.
    for r in data:
        for target in r.get("facts", []):
            p = target[1]
            expected = {
                "主要病原包括": "vet:pathogen",
                "寄生在": "vet:location",
                "用于治疗": "vet:treat",
            }.get(p)
            if p == "引起" and target[0] == "心丝虫":
                expected = "vet:causes"
            if len(target) == 3:
                target.append({})
            target[3]["ontology_predicate"] = expected
    return data


def documents(filename, con=None):
    """One graph per source document, no shared state or vocabulary."""
    sources = {}
    for r in read_jsonl(EXAMPLES / filename):
        if con is not None:
            page = con.execute(
                "SELECT u.text FROM standard_units u JOIN standard_versions v ON u.version=v.id WHERE v.digest=? AND u.code=?",
                (r["digest"], r["page"]),
            ).fetchone()
            if not page or re.sub(r"\s+", "", page[0]).count(r["excerpt"]) != 1:
                raise ValueError(f"无法回查独立样例 {r['source']} {r['page']}")
        sources.setdefault(r["source"], []).append(r)
    result = {}
    for source, rows in sources.items():
        units = [Unit(r["unit"], r.get("page", source), r["excerpt"]) for r in rows]
        result[source] = {}
        for version in ("2", "3"):
            graph = nlp.graph(
                source, units, [], [], extraction_mode="open", open_ie_version=version
            )
            result[source][version] = score(graph, units, rows)
    return result


def table_targets():
    for i, column in enumerate((2, 3)):
        for j, p in enumerate(("化学名", "英文名"), 2):
            yield (
                f"T3R1C{column}",
                p,
                f"T3R{j}C{column}",
                f"T3R{j}C1",
                f"T3R{j}C{column}",
            )
    for i in range(7):
        subject = f"T5R{i + 2}C2"
        kind = f"T5R{2 if i < 3 else 5}C1"
        yield subject, "分类", kind, "T5R1C1", kind
        cell = f"T5R{i + 2}C3"
        yield subject, "LD50（大鼠）", cell, "T5R1C3", cell
        product = f"T6R2C{i + 2}"
        yield product, "产品状态", "T6R1C3" if i else "T6R1C2", None, product


def table_score(g, units, version):
    texts = {u.code: u.text for u in units}
    mentions = {m["id"]: m for m in g["mentions"]}
    nodes = {n["id"]: n for n in g["nodes"]}
    expected = set(table_targets())
    correct = set()
    errors = []
    count = 0
    for r in g["relations"]:
        if r["extraction_method"] != "table":
            continue
        count += 1
        m = mentions.get(r.get("subject_mention"), {})
        s = m.get("unit", "")
        obj = (
            mentions.get(r.get("object_mention"), {}).get("unit")
            or r["object"].split("/")[-1]
        )
        header = [k.split("/")[-1] for k in r.get("predicate_evidence", [])]
        cell = r["evidence"].split("/")[-1]
        target = (s, r["predicate"], obj, header[0] if len(header) == 1 else None, cell)
        context = {k.split("/")[-1] for k in r.get("context", [])}
        structure = r["predicate"] == "产品状态"
        if (
            target in expected
            and target not in correct
            and r["subject"]
            == m["node"]
            == f"{version}/{s.split('R')[0]}/{texts[s].strip()}"
            and nodes[r["object"]]["name"] == texts[obj].strip()
            and r["polarity"] == "肯定"
            and r["modality"] == "表格陈述"
            and (
                (
                    structure
                    and not header
                    and r["predicate_source"] == "structure"
                    and r["raw_predicate"] is None
                    and obj in context
                )
                or (
                    not structure
                    and r["predicate_source"] == "header"
                    and header[0] in context
                    and s in context
                    and r["raw_predicate"] == texts[header[0]]
                )
            )
            and all(
                g["evidence"][k]["text"] == texts[g["evidence"][k]["unit"]]
                for k in [r["evidence"], *r["context"]]
            )
        ):
            correct.add(target)
        else:
            errors.append(r["id"])
    markers = {
        u.code
        for u in units
        if u.code.startswith("T6R") and u.text.strip() in ("√", "×")
    }
    kept = {r["evidence"].split("/")[-1] for r in g.get("table_observations", [])}
    return {
        "precision": fraction(len(correct), count),
        "recall": fraction(len(correct), len(expected)),
        "markers": fraction(len(markers & kept), len(markers)),
        "errors": errors,
    }


def identity_checks(g):
    """Check only independently specified same/different pairs and wrong links."""
    ms = g["mentions"]

    def get(unit, text):
        return next((m for m in ms if m["unit"] == unit and m["text"] == text), None)

    def relation(unit, raw):
        return next(
            (
                r
                for r in g["relations"]
                if r["evidence"].endswith("/" + unit) and r["raw_predicate"] == raw
            ),
            {},
        )

    def pair(a, b, same):
        return bool(a and b and (a["node"] == b["node"]) == same)

    p48 = relation("P48", "研发")
    use = relation("P48", "用于治疗")
    nodes = {n["id"]: n for n in g["nodes"]}
    checks = {
        "speaker": pair(get("P48", "我司"), get("P53", "我司"), True),
        "product": bool(
            p48
            and use
            and p48["object"] == use["subject"]
            and use["modality"] == "计划"
        ),
        "class_distinct": bool(
            use
            and nodes[use["subject"]].get("class_concept")
            and not nodes[use["subject"]]["concept"]
        ),
        "table_scope": pair(get("T5R2C2", "A"), get("T6R2C2", "A"), False),
        "study_scope": pair(
            get("P132", "致突变性试验"), get("P134", "致突变性试验"), False
        ),
    }
    return checks


def link_checks(g):
    """Pinned v1.2.2 assignments and appropriate abstentions, scored separately."""
    expected = [
        ("P35", 160, "寄生虫", "C-29273d3c33fba6de"),
        ("P36", 37, "驱虫药", "C-b396487caf2fad34"),
        ("P40", 60, "剂型", "C-b2efca20d6b660cb"),
        ("P40", 63, "滴剂", "C-31f2dc72488d40f9"),
        ("P40", 70, "喷剂", "C-a9ce762068ea4c7a"),
        ("P40", 74, "滴剂", "C-31f2dc72488d40f9"),
    ]
    abstain = [("P40", 66, "浇泼剂"), ("P40", 50, "经皮"), ("P35", 124, "寄生虫感染")]
    found = {(m["unit"], m["start"], m["text"]): m["concept"] for m in g["mentions"]}
    return {
        "expected_links": fraction(
            sum(found.get((u, a, t)) == cid for u, a, t, cid in expected), len(expected)
        ),
        "expected_abstentions": fraction(
            sum(k in found and found[k] is None for k in abstain), len(abstain)
        ),
    }


def report(g, units, version):
    relations = g["relations"]
    prose = [r for r in relations if r["extraction_method"] != "table"]
    return {
        "total": len(relations),
        "prose": len(prose),
        "paragraphs": len({r["evidence"] for r in prose}),
        "participants": len({r[k] for r in relations for k in ("subject", "object")}),
        "mentions": len(g["mentions"]),
        "linked": sum(bool(m["concept"]) for m in g["mentions"]),
        "ambiguous": Counter(
            m["text"] for m in g["mentions"] if m["choices"] and not m["concept"]
        ),
        "methods": Counter(r["extraction_method"] for r in relations),
        "mapping": Counter(r["mapping_status"] for r in relations),
        "diagnostics": Counter(c["status"] for c in g["relation_candidates"]),
        "excerpt_scores": score(g, units, labels()),
        "table": table_score(g, units, version),
        "identity": identity_checks(g),
        "link_checks": link_checks(g),
    }


def run(con, baseline, units):
    if (
        digest(json.dumps(baseline, sort_keys=True, ensure_ascii=False).encode())
        != BASELINE
    ):
        raise ValueError("需要未经筛选的 T-027 原始导出")
    [document] = baseline["documents"]
    src = baseline["documents"][document]
    if src["digest"] != digest(SAMPLE.read_bytes()):
        raise ValueError("样例文档已变化")
    config = baseline["config"]
    records = json.loads(
        con.execute(
            "SELECT snapshot FROM versions WHERE library=? AND version=?",
            (baseline["library"], baseline["version"]),
        ).fetchone()[0]
    )
    semantic.annotate(records, config["type_catalog"])
    model = pilot_model(config, records)
    version = src["corpus_version"]
    report_data = {"T-027": report(baseline, units, version)}
    for key, lexicon, guided, mode in [
        ("A", False, False, "hybrid"),
        ("B", True, False, "hybrid"),
        ("C", True, True, "ontology"),
        ("D", True, True, "hybrid"),
    ]:
        g = nlp.graph(
            document,
            units,
            records if lexicon else [],
            config["relations"] if mode == "hybrid" else ["表格属性"],
            extraction_mode=mode,
            corpus_version=version,
            open_ie_version="3",
            ontology=model if guided else config["ontology"],
        )
        report_data[key] = report(g, units, version)
    return {
        "baseline": BASELINE,
        "groups": report_data,
        "calibration": documents("relations-chp.jsonl", con),
        "independent": documents("relations-vet-holdout.jsonl"),
        "lexicon_issues": link_quality.issues(records, baseline["mentions"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="只读对照 T-027 与本体试点，不写入工作台"
    )
    parser.add_argument("--baseline", type=Path, default=WORK / "T-027-ie2-live.json")
    parser.add_argument("--db", type=Path, default=WORK / "workbench.sqlite3")
    parser.add_argument(
        "--graph", type=Path, help="单独核对同一文档和词库版本的完整任务导出"
    )
    parser.add_argument(
        "--independent", action="store_true", help="仅运行独立文档，不需要工作台"
    )
    args = parser.parse_args()
    if args.graph:
        graph = load(args.graph)
        if (
            len(graph["documents"]) != 1
            or graph["library"] != "research"
            or graph["version"] != "v1.2.2"
        ):
            raise ValueError("链接评测需要 research v1.2.2 的单文档原始结果")
        doc = next(iter(graph["documents"].values()))
        source = SAMPLE.read_bytes()
        if doc["digest"] != digest(source):
            raise ValueError("需要与标注匹配的原始立项文档")
        data = report(graph, read_units(SAMPLE.name, source), doc["corpus_version"])
    elif args.independent:
        data = documents("relations-vet-holdout.jsonl")
    else:
        con = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            data = run(
                con, load(args.baseline), read_units(SAMPLE.name, SAMPLE.read_bytes())
            )
        finally:
            con.close()
    print(json.dumps(data, ensure_ascii=False, indent=2))
