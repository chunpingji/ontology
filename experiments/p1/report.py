"""Offline scoring. Simulated additions exist only in short-lived evaluation lists."""

import argparse
import csv
from collections import Counter
from pathlib import Path

from evaluate_relations import EXAMPLES, fraction, read_jsonl, score

from .judge import cases, prepare
from .metrics import collect, tokens
from .propose import SETS, WORK, fingerprint, is_prose, load, save, segments

ARMS = ("p0", "grounded", "guarded", "decider", "combined")


def includes(row, arm):
    if arm == "p0" or row["kind"] != "novel":
        return False
    if arm in ("combined", "guarded") and row["guard"]:
        return False
    return arm not in ("combined", "decider") or row["decision"] == "accept"


def simulate(graph, units, rows, arm):
    result = {
        key: list(graph[key])
        for key in ("mentions", "relations", "relation_candidates")
    }
    result["evidence"] = dict(graph["evidence"])
    texts = {u.code: u.text for u in units}
    for c in rows:
        if not includes(c, arm):
            continue
        key = "p1/" + c["id"]
        unit = c["unit"]
        result["evidence"][key] = {"text": texts[unit], "unit": unit}
        rel = dict(c, raw_predicate=c["predicate"], evidence=key)
        for side in ("subject", "object"):
            ref = key + "/" + side
            result["mentions"].append(dict(c[side], unit=unit, id=ref))
            rel[side + "_mention"] = ref
        result["relations"].append(rel)
    return result


def aggregate(scores):
    out = {}
    for metric in (
        "candidate_recall",
        "precision",
        "recall",
        "evidence_spans",
        "review_recall",
    ):
        counts = [tuple(map(int, s[metric].split("/"))) for s in scores if s[metric]]
        out[metric] = fraction(sum(a for a, b in counts), sum(b for a, b in counts))
    out["predicate_positions"] = sum(s["predicate_positions"] for s in scores)
    out["excerpts"] = sum(s["excerpts"] for s in scores)
    return out


def evaluation(graphs, docs, ledger, sample_only=False):
    labels = [
        r
        for f in ("relations-baseline.jsonl", "relations-p0.jsonl")
        for r in read_jsonl(EXAMPLES / f)
        if r["source"] == "sample"
    ]
    extra = read_jsonl(EXAMPLES / "relations-p1.jsonl")
    groups = {
        "original": labels,
        "challenge": extra,
        "sample_union": labels + extra,
    }
    if not sample_only:
        groups["english"] = read_jsonl(EXAMPLES / SETS[0])
        groups["chp"] = read_jsonl(EXAMPLES / SETS[1])
    result = {}
    for name, annotations in groups.items():
        by_source = {}
        for row in annotations:
            by_source.setdefault(row["source"], []).append(row)
        result[name] = {}
        for arm in ARMS:
            per_doc = {}
            for source, rows in by_source.items():
                units = docs[source]
                additions = [c for c in ledger if c["source"] == source]
                g = simulate(graphs[source], units, additions, arm)
                per_doc[source] = score(g, units, rows)
            result[name][arm] = dict(
                aggregate(list(per_doc.values())), documents=per_doc
            )
    return result


def counts(items):
    novel = [r for r in items if r["kind"] == "novel"]
    return {
        "raw": len(items),
        "kinds": Counter(r["kind"] for r in items),
        "invalid": Counter(r["reason"] for r in items if r["kind"] == "invalid"),
        "guards": Counter(c["guard"] for c in novel if c["guard"]),
        "decisions": Counter(c["decision"] for c in novel),
        "simulated_additions": {a: sum(includes(c, a) for c in novel) for a in ARMS},
    }


def read_results(folder, base, graph_path, stage="judgment"):
    graphs, docs, inputs, proposals = prepare(folder, base, graph_path)
    target = folder / stage
    meta = load(target / "judge.json")
    ledger = load(target / "grounded.json")
    if meta["evidence"] != fingerprint(ledger) or meta["proposals"] != fingerprint(
        proposals
    ):
        raise ValueError("模型候选已变化")
    if not (target / "complete.json").exists():
        raise ValueError("裁决未结束")
    answers = read_optional(target / "answers.jsonl")
    if [(r["stage"], r["source"], r["id"]) for r in answers] != [
        (stage, s, key)
        for stage, s, key, *_ in cases(ledger, graphs, inputs, meta["controls"])
    ]:
        raise ValueError("裁决批次不完整或顺序变化")
    choices = {r["id"]: r["answer"]["choice"] for r in answers}
    for c in ledger:
        if c["kind"] == "novel":
            c["decision"] = choices[c["id"]]
    return graphs, docs, ledger, answers


def read_optional(path):
    return read_jsonl(path) if path.exists() else []


def report(folder, base, graph_path, out, split=False):
    stage = "split" if split else "judgment"
    graphs, docs, ledger, answers = read_results(folder, base, graph_path, stage)
    target = folder / stage
    requests = read_jsonl(folder / "requests.jsonl") + read_optional(
        target / "requests.jsonl"
    )
    telemetry = read_jsonl(folder / "hardware.jsonl")
    discovery = load(folder / "discovery.json")
    discovery.setdefault("mode", "batch")
    sample_only = discovery["mode"] == "prose"
    result = {
        "discovery": discovery,
        "judge": load(target / "judge.json"),
        "scores": evaluation(graphs, docs, ledger, sample_only),
        "p0": load(base / "baseline.json"),
        "performance": {},
        "candidates": {},
    }
    if result["discovery"].get("mode") == "sentence":
        # Paired subset of the full run. An independent rerun can have different outputs.
        chosen = {
            k
            for k, seg in segments("sample", docs["sample"]).items()
            if is_prose(seg["text"])
        }
        batches = {
            p["batch"]
            for p in read_jsonl(folder / "proposals.jsonl")
            if p["source"] == "sample" and p["keys"][0] in chosen
        }
        subset = [
            r
            for r in ledger
            if r["source"] == "sample" and int(r["id"].split(":")[1]) in batches
        ]
        ids = {r["id"] for r in subset}
        replay = [
            r
            for r in requests
            if r["source"] == "sample"
            and (
                (r["stage"] == "qwen" and r["batch"] in batches)
                or (r["stage"] == "decider" and r["batch"] in ids)
            )
        ]
        result["prose_replay"] = {
            "performance": collect(replay, telemetry, ["sample"]),
            "counts": counts(subset),
            "scores": evaluation(graphs, docs, subset, True)["sample_union"],
        }
    for group, selected in {
        "all": list(docs) + ["synthetic"],
        "sample": ["sample"],
        "english": [s for s in docs if "dogs" in s or "cats" in s],
        "chp": [s for s in docs if s.startswith("chp-")],
    }.items():
        if sample_only and group not in ("all", "sample"):
            continue
        result["performance"][group] = collect(requests, telemetry, selected)
        result["candidates"][group] = counts(
            [c for c in ledger if c["source"] in selected]
        )
    if any(r["stage"] == "control" for r in answers):
        choices = {r["id"]: r["answer"]["choice"] for r in answers}
        result["controls"] = [
            {
                "id": r["id"],
                "issue": r["issue"],
                "expected": r["expected"],
                "actual": choices[r["id"]],
            }
            for r in read_jsonl(EXAMPLES / "relations-p1-controls.jsonl")
        ]
        result["pending"] = Counter(
            r["answer"]["choice"] for r in answers if r["stage"] == "pending"
        )
    result["phase_seconds"] = {
        "discovery": load(folder / "complete.json")["elapsed"],
        "alignment": load(target / "judge.json")["align_seconds"],
        "judgment_including_controls": load(target / "complete.json")["elapsed"],
    }
    out.mkdir(exist_ok=True, parents=True)
    save(out / "summary.json", result)
    with (out / "hardware.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "phase",
                "at",
                "cpu_pct",
                "ram_bytes",
                "gpu",
                "gpu_pct",
                "vram_bytes",
                "total_bytes",
                "watts",
            ]
        )
        for row in telemetry:
            for gpu in row.get("gpus", []):
                writer.writerow(
                    [
                        row["phase"],
                        row["at"],
                        row["cpu_pct"],
                        row["ram_bytes"],
                        gpu["index"],
                        gpu["util"],
                        gpu["mem_used"],
                        gpu["mem_total"],
                        gpu["power"],
                    ]
                )
    with (out / "requests.csv").open("w", encoding="utf-8-sig", newline="") as f:
        keys = [
            "stage",
            "source",
            "batch",
            "attempt",
            "at",
            "seconds",
            "status",
            "error",
            "chars",
            "count",
            "returned",
            "bytes",
        ]
        writer = csv.writer(f)
        writer.writerow(
            keys
            + [
                "input_tokens",
                "output_tokens",
                "prompt_ms",
                "decode_ms",
                "cached_tokens",
            ]
        )
        for r in requests:
            t = r.get("timings") or {}
            writer.writerow(
                [r.get(k) for k in keys]
                + [
                    tokens(r, "in"),
                    tokens(r, "out"),
                    t.get("prompt_ms"),
                    t.get("predicted_ms"),
                    t.get("cache_n"),
                ]
            )
    for group, scores in result["scores"].items():
        print(group, {arm: (r["recall"], r["precision"]) for arm, r in scores.items()})
    print(result["candidates"]["all"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线评分，不发模型请求")
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--base", type=Path, default=WORK / "p1-base")
    parser.add_argument("--graph", type=Path, default=WORK / "T-028-p0-live.json")
    parser.add_argument("--split", action="store_true")
    args = parser.parse_args()
    report(args.folder, args.base, args.graph, args.out, args.split)
