"""Offline evidence and optional comparison. Evaluation data is never loaded for inference."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

from experiments.p1.propose import load, save

from .graph import assemble


def score(sites, graphs, check):
    doc = graphs["published"]["document"]
    if doc["sha256"] != check["sha256"]:
        raise ValueError("基准与文档不匹配")
    targets = {
        (u, offset, p): set(product(subjects, objects))
        for u, offset, p, subjects, objects in check["sites"]
    }
    predicted = defaultdict(set)
    for graph in graphs.values():
        for edge in graph["edges"]:
            predicted[edge["evidence"]].add((edge["subject"], edge["object"]))
    if set(targets) != {
        (s["unit"], s["trigger"]["start"], s["predicate"]) for s in sites
    }:
        raise ValueError("参考与实测的谓词位置不一致")
    report = {}
    for layer in graphs:
        matched = expected = returned = 0
        differences = []
        for site in sites:
            if site["layer"] != layer:
                continue
            truth = targets[site["unit"], site["trigger"]["start"], site["predicate"]]
            pairs = predicted[site["id"]]
            expected += len(truth)
            returned += len(pairs)
            matched += len(truth & pairs)
            site["match"] = len(truth & pairs)
            site["expected"] = len(truth)
            if truth != pairs:
                differences.append(
                    {
                        "site": site["id"],
                        "reference_only": sorted(truth - pairs),
                        "output_only": sorted(pairs - truth),
                    }
                )
        report[layer] = {
            "exact": matched,
            "expected": expected,
            "returned": returned,
            "differences": differences,
        }
    examples = check["examples"]
    expected = set(product(examples[0], [examples[1]], examples[2]))
    found = {
        (e["subject"], e["predicate"], e["object"])
        for e in graphs["published"]["edges"]
    }
    report.update(
        examples={
            "hits": len(expected & found),
            "total": len(expected),
            "missing": sorted(expected - found),
        },
        basis=check["basis"],
    )
    return report


def stats(logs):
    usage = [r["usage"] for r in logs if r.get("usage")]
    return {
        "calls": len(logs),
        "successful": sum("error" not in r for r in logs),
        "seconds": round(sum(r["seconds"] for r in logs), 2),
        "input_tokens": sum(u["prompt_tokens"] for u in usage),
        "output_tokens": sum(u["completion_tokens"] for u in usage),
        "reasoning_tokens": sum(
            u["completion_tokens_details"]["reasoning_tokens"] for u in usage
        ),
    }


def summarize(graphs, sites, plans, logs, batch):
    summary = {
        "units": batch["units"],
        "pipelines": batch["pipelines"],
        "properties": [],
        "totals": {},
        "generation": stats([x for x in logs if x["source"] == "compile"]),
        "extraction": stats([x for x in logs if x["source"] == "extract"]),
    }
    for name, g in graphs.items():
        local = [s for s in sites if s["layer"] == name]
        summary["totals"][name] = {
            "occurrences": len(local),
            "sites_with_edges": len(g["evidence"]),
            "proposed": sum(x["proposed"] for x in local),
            "nodes": len(g["nodes"]),
            "edges": len(g["edges"]),
            "rejected": len(g["rejected"]),
            "mapping_status": dict(Counter(e["mapping_status"] for e in g["edges"])),
            "stance": dict(Counter(e["stance"] for e in g["edges"])),
        }
    for plan in plans:
        card = plan["card"]
        group = [s for s in sites if s["plan"] == plan["key"]]
        summary["properties"].append(
            {
                "key": plan["key"],
                "status": plan["status"],
                "subject": (card["subject"] or {}).get("name"),
                "predicate": card["predicate"]["name"],
                "object": (card["object"] or {}).get("name"),
                "occurrences": len(group),
                "proposed": sum(x["proposed"] for x in group),
                "edges": sum(x["accepted"] for x in group),
                "inference": stats(
                    [x for x in logs if x["batch"].startswith(plan["key"] + "-")]
                ),
            }
        )
    return summary


def write_table(path, graph):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "编号",
                "状态",
                "建议主语类型",
                "主语",
                "规范谓词",
                "宾语",
                "建议宾语类型",
                "原词",
                "语气",
                "限定语",
                "段落",
                "主语范围",
                "谓词范围",
                "宾语范围",
                "定位提示",
                "疑似并列项",
                "原句",
                "类型核验",
                "审核状态",
                "属性 ID",
                "变更单",
            ]
        )
        nodes = {n["id"]: n for n in graph["nodes"]}

        def bounds(span):
            return f"[{span['start']},{span['end']})"

        for e in graph["edges"]:
            source = graph["evidence"][e["evidence"]]
            s, o = e["subject_span"], e["object_span"]
            writer.writerow(
                [
                    e["id"],
                    e["property_status"],
                    nodes[e["source"]]["suggested_type"],
                    e["subject"],
                    e["predicate"],
                    e["object"],
                    nodes[e["target"]]["suggested_type"],
                    e["raw_predicate"],
                    e["stance"],
                    " / ".join(q["text"] for q in e["qualifiers"]),
                    source["unit"],
                    bounds(s),
                    bounds(source["trigger"]),
                    bounds(o),
                    "重复写法，按句法依存距离定位"
                    if any(x.get("alignment") for x in (s, o, *e["qualifiers"]))
                    else "",
                    "、".join(
                        "主语" if side == "subject" else "宾语"
                        for side in e["possible_coordination"]
                    ),
                    source["sentence"]["text"],
                    e["mapping_status"],
                    e["review_status"],
                    e["predicate_id"],
                    e["proposal"],
                ]
            )


def run(folder, source, check=None):
    graphs, sites, plans, logs = assemble(folder, source)
    batch = load(folder / "inputs.json")
    summary = summarize(graphs, sites, plans, logs, batch)
    if check:
        summary["comparison"] = score(sites, graphs, load(check))
    for name, g in graphs.items():
        save(folder / (name + ".json"), g)
        write_table(folder / (name + ".csv"), g)
    save(folder / "sites.json", sites)
    save(folder / "summary.json", summary)
    viewer = Path(__file__).with_name("viewer.html")
    if viewer.exists():
        data = {
            "graphs": graphs,
            "plans": plans,
            "sites": sites,
            "summary": summary,
            "frames": batch["frames"],
        }
        probes = folder / "probes/results.json"
        if probes.exists():
            data["probes"] = load(probes)
        txt = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        )
        (folder / "index.html").write_text(
            viewer.read_text(encoding="utf8").replace("__DATA__", txt), encoding="utf8"
        )
    print(summary["totals"])
    print(summary.get("comparison", ""))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description="离线校验并导出分开的正式定义与试验定义结果"
    )
    cli.add_argument("folder", type=Path)
    cli.add_argument("source", type=Path)
    cli.add_argument("--check", type=Path)
    args = cli.parse_args()
    run(args.folder, args.source, args.check)
