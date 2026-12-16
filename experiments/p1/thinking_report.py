"""Audit the two arms, including retries, additional discovery and per-segment costs."""

import argparse
import csv
from collections import Counter, defaultdict
from math import comb
from pathlib import Path

from backend.documents import SAMPLE, digest, read_units
from evaluate_relations import EXAMPLES, read_jsonl, score

from . import assist_report
from .metrics import hardware, percentile, performance
from .propose import WORK, fingerprint, load, save
from .report import evaluation, simulate
from .review import FIELDS
from .thinking import ARMS, REFERENCE
from .verify import read_csv


def reasoning(row):
    return ((row.get("usage") or {}).get("completion_tokens_details") or {}).get(
        "reasoning_tokens"
    )


def split_requests(keys, rows, enabled):
    by_segment = {k: {"qwen": [], "decider": []} for k in keys}
    for row in rows:
        stage = row["stage"]
        batch = row["batch"].split("/")
        if stage == "qwen":
            if row.get("thinking") is not enabled or not row.get("paired_hash"):
                raise ValueError("请求未正确标记 Thinking 或缺少请求摘要")
            key = batch[0]
        elif stage == "decider":
            key = batch[1]
        else:
            raise ValueError("未知模型阶段")
        by_segment[key][stage].append(row)
    out = {}
    for key, requests in by_segment.items():
        q = requests["qwen"]
        d = requests["decider"]
        if not q:
            raise ValueError(f"{key} 缺少主请求")
        if q[0]["batch"] not in (key + "/ids", key + "/open"):
            raise ValueError("主请求类型不符")
        calls = defaultdict(list)
        for r in q:
            calls[r["batch"]].append(r)
        if (
            len(calls) > 2
            or len(calls) == 2
            and list(calls) != [key + "/ids", key + "/open"]
        ):
            raise ValueError("非预期的开放发现请求")
        for attempts in calls.values():
            if [r["attempt"] for r in attempts] not in ([1], [1, 2]) or (
                len(attempts) == 2 and "error" not in attempts[0]
            ):
                raise ValueError("重试次数或次序异常")
        primary = next(iter(calls.values()))
        if len(calls) == 2 and "error" in primary[-1]:
            raise ValueError("失败的主请求不能生成补充提议")
        returned = sum(v[-1].get("returned", 0) for v in calls.values())
        failed = any("error" in v[-1] for v in calls.values())
        out[key] = {
            "primary": primary[0]["batch"],
            "first": primary[0].get("error", "ok"),
            "last": primary[-1].get("error", "ok"),
            "supplement": calls[key + "/open"][-1].get("error", "ok")
            if len(calls) == 2
            else None,
            "attempts": len(q),
            "proposals": returned,
            "discovery": "partial" if failed else "complete" if returned else "empty",
            "qwen_s": sum(r["seconds"] for r in q),
            "decider_s": sum(r["seconds"] for r in d),
            "model_s": sum(r["seconds"] for r in q + d),
            "decider": len(d),
            "input": sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in q),
            "output": sum(
                (r.get("usage") or {}).get("completion_tokens", 0) for r in q
            ),
            "reasoning": sum(reasoning(r) or 0 for r in q),
            "first_s": primary[0]["seconds"],
            "primary_s": sum(r["seconds"] for r in primary),
            "at": primary[0]["at"],
        }
    return out


def compare_requests(keys, requests):
    """Match the first call per sentence and every shared retry by normalized wire hash."""
    cases = {a: split_requests(keys, requests[a], a == "on") for a in ARMS}
    hashed = {}
    for arm in ARMS:
        hashed[arm] = {
            (r["batch"], r["attempt"]): r["paired_hash"]
            for r in requests[arm]
            if r["stage"] == "qwen"
        }
    shared = hashed["off"].keys() & hashed["on"].keys()
    if any(hashed["off"][k] != hashed["on"][k] for k in shared):
        raise ValueError("同一片段的请求存在开关以外的差异")
    expected = []
    for i, key in enumerate(keys):
        if cases["off"][key]["primary"] != cases["on"][key]["primary"]:
            raise ValueError("主提议方式不一致")
        expected.extend((arm, key) for arm in (ARMS if i % 2 == 0 else reversed(ARMS)))
    actual = sorted(expected, key=lambda t: cases[t[0]][t[1]]["at"])
    if actual != expected:
        raise ValueError("组间顺序有误")
    return cases, len(shared)


def paired(cases, prop):
    def state(k):
        off, on = [cases[a][k][prop] == "ok" for a in ARMS]
        return (
            "both"
            if off and on
            else "off_only"
            if off
            else "on_only"
            if on
            else "neither"
        )

    counts = Counter(state(k) for k in cases["off"])
    # Two-sided conditional binomial test on discordant pairs. Descriptive on this one document.
    x, y = counts["off_only"], counts["on_only"]
    n = x + y
    p = min(1, 2 * sum(comb(n, i) for i in range(min(x, y) + 1)) / 2**n)
    return {"outcomes": counts, "discordant": n, "exact_p": p}


def measure(rows, cases):
    q = [r for r in rows if r["stage"] == "qwen"]
    vals = [reasoning(r) for r in q if reasoning(r) is not None]
    if any(
        v < 0 or v > r["usage"]["completion_tokens"]
        for r in q
        if (v := reasoning(r)) is not None
    ):
        raise ValueError("推理 token 计数与输出量矛盾")
    samples = list(cases.values())
    return {
        "first_valid": sum(x["first"] == "ok" for x in samples),
        "primary_valid": sum(x["last"] == "ok" for x in samples),
        "primary_failed": [k for k, x in cases.items() if x["last"] != "ok"],
        "supplements": sum(x["supplement"] is not None for x in samples),
        "supplement_failures": sum(
            x["supplement"] not in (None, "ok") for x in samples
        ),
        "all_valid": sum(
            x["last"] == "ok" and x["supplement"] in (None, "ok") for x in samples
        ),
        "primary_seconds": sum(x["primary_s"] for x in samples),
        "first_seconds": sum(x["first_s"] for x in samples),
        "model_seconds": sum(x["model_s"] for x in samples),
        "segment_p50": percentile([x["model_s"] for x in samples], 0.5),
        "segment_p95": percentile([x["model_s"] for x in samples], 0.95),
        "reasoning_tokens": sum(vals),
        "reasoning_p50": percentile(vals, 0.5),
        "reasoning_p95": percentile(vals, 0.95),
        "reasoning_max": max(vals, default=None),
        "reasoning_at_max": vals.count(max(vals)) if vals else 0,
        "reasoning_nonzero": sum(v > 0 for v in vals),
        "reported": len(vals),
        "reasoning_present": sum(bool(x.get("reasoning_present")) for x in q),
        "other_output_tokens": sum(
            r["usage"]["completion_tokens"] - reasoning(r)
            for r in q
            if reasoning(r) is not None
        ),
        "service_prompt_seconds": sum(
            (r.get("timings") or {}).get("prompt_ms", 0) for r in q
        )
        / 1000,
        "service_decode_seconds": sum(
            (r.get("timings") or {}).get("predicted_ms", 0) for r in q
        )
        / 1000,
        "timing_samples": sum(bool(r.get("timings")) for r in q),
        "cached_prompt_tokens": sum(
            (
                ((r.get("usage") or {}).get("prompt_tokens_details") or {}).get(
                    "cached_tokens", 0
                )
            )
            for r in q
        ),
        "finish": Counter(r.get("finish", "missing") for r in q),
    }


def compare(target):
    reference = load(REFERENCE / "plan.json")
    keys = [r["key"] for r in reference if not r["skip"]]
    requests = {}
    configs = []
    for arm in ARMS:
        folder = target / arm
        meta = load(folder / "summary.json")
        config = meta["run"]
        generation = config["generation"]
        if (
            config["arm"] != arm
            or not config["refresh"]
            or config["replay"]
            or generation
            != {
                "temperature": 0,
                "max_tokens": 1536,
                "chat_template_kwargs": {"enable_thinking": arm == "on"},
            }
            or config["generation_settings_hash"] != fingerprint(generation)
            or load(folder / "plan.json") != reference
        ):
            raise ValueError(f"{arm} 配置或语料选择异常")
        configs.append(
            {
                k: v
                for k, v in config.items()
                if k not in ("arm", "generation", "generation_settings_hash")
            }
        )
        for name, sha in meta["annotations"].items():
            if digest((EXAMPLES / name).read_bytes()) != sha:
                raise ValueError("评测标注已变化")
        rows = read_jsonl(folder / "requests.jsonl")
        requests[arm] = rows
        audit = read_csv(folder / "review.csv")
        if (
            Counter(x["处理"] for x in audit) != meta["review"]
            or Counter(x["分类"] for x in audit if x["候选"]) != meta["kinds"]
        ):
            raise ValueError("复核记录与分类数量不符")
        if {x["候选"] for x in audit if x["分类"] == "novel"} != {
            r["batch"] for r in rows if r["stage"] == "decider"
        }:
            raise ValueError("模型四问与本地送核清单不符")
        for stage in ("qwen", "decider"):
            records = [r for r in rows if r["stage"] == stage]
            values = performance(records)
            if stage == "qwen":
                hw = hardware(read_jsonl(folder / "hardware.jsonl"), records)
                if fingerprint(hw) != fingerprint(meta[stage]["host"]):
                    raise ValueError("硬件汇总不符")
            if meta[stage]["outcomes"].get("cached") or any(
                v != meta[stage][k] for k, v in values.items()
            ):
                raise ValueError("缓存命中或请求计数不符")
    if configs[0] != configs[1]:
        raise ValueError("两组配置不一致")
    cases, shared = compare_requests(keys, requests)
    result = {
        "segments": len(keys),
        "matched_requests": shared,
        "first": paired(cases, "first"),
        "after_retry": paired(cases, "last"),
        "discovery_pairs": {
            state: Counter(
                cases["on"][k]["discovery"]
                for k in keys
                if cases["off"][k]["discovery"] == state
            )
            for state in ("complete", "empty", "partial")
        },
    }
    for arm in ARMS:
        s = load(target / arm / "summary.json")
        if sum(c["proposals"] for c in cases[arm].values()) != s["raw"]:
            raise ValueError("提议数与实际返回行数不符")
        if (
            not s["decider"]["failures"]
            and Counter(c["discovery"] for c in cases[arm].values()) != s["states"]
        ):
            raise ValueError("逐句状态和请求记录不符")
        result[arm] = measure(requests[arm], cases[arm])
    return result, cases


def export_cases(target, cases):
    fields = {
        "first": "首次",
        "last": "重试后",
        "supplement": "补充发现",
        "attempts": "发现尝试数",
        "proposals": "返回提议数",
        "discovery": "发现状态",
        "qwen_s": "发现秒",
        "decider_s": "四问秒",
        "model_s": "模型合计秒",
        "decider": "四问请求数",
        "input": "发现输入",
        "output": "发现输出",
        "reasoning": "推理token",
    }
    with (target / "逐句对照.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["片段", "先运行", "主请求"]
            + [arm + "_" + v for arm in ARMS for v in fields.values()]
        )
        for n, k in enumerate(cases["off"]):
            values = [cases[arm][k][field] for arm in ARMS for field in fields]
            w.writerow(
                [k, ARMS[n % 2], cases["off"][k]["primary"].split("/")[1]]
                + [round(v, 4) if isinstance(v, float) else v for v in values]
            )


def rescue(folder, cases):
    """Replay the frozen alternatives only for primary failures. No extra model calls."""
    keys = {k for k, c in cases["off"].items() if c["last"] != "ok"}
    ledger = []
    for arm in ARMS:
        for r in read_jsonl(folder / arm / "results.jsonl"):
            if (r["key"] in keys) == (arm == "on"):
                ledger.extend(dict(c, source="sample") for c in r["rows"])
    evaluated = evaluation(
        {"sample": load(WORK / "T-028-p0-live.json")},
        {"sample": read_units(SAMPLE.name, SAMPLE.read_bytes())},
        ledger,
        True,
    )
    return {
        "keys": sorted(keys),
        "rescued": sum(cases["on"][k]["last"] == "ok" for k in keys),
        "discovery": Counter(cases["on"][k]["discovery"] for k in sorted(keys)),
        "additional_seconds": sum(cases["on"][k]["model_s"] for k in sorted(keys)),
        "additional_reasoning": sum(cases["on"][k]["reasoning"] for k in keys),
        "priority": sum(c.get("decision") == "accept" for c in ledger),
        "score": evaluated["sample_union"]["combined"]["documents"]["sample"],
    }


def review_id(row):
    """Use the same review for identical assertions, independently of arm or order."""
    return fingerprint(
        [
            row[k]
            for k in (
                "出处",
                "段内区间",
                "主语",
                "谓词",
                "宾语",
                "极性",
                "语气",
                "限定",
                "条件",
                "原文",
            )
        ]
    )[:16]


def label_priorities(folder):
    """Evaluate single candidates after inference. The document-level score still uses union deduplication."""
    annotations = [
        row
        for name in (
            "relations-baseline.jsonl",
            "relations-p0.jsonl",
            "relations-p1.jsonl",
        )
        for row in read_jsonl(EXAMPLES / name)
        if row["source"] == "sample"
    ]
    units = read_units(SAMPLE.name, SAMPLE.read_bytes())
    empty = {"mentions": [], "relations": [], "relation_candidates": [], "evidence": {}}
    labels = {arm: {} for arm in ARMS}
    for arm in ARMS:
        for seg in read_jsonl(folder / arm / "results.jsonl"):
            for c in seg["rows"]:
                if c.get("decision") != "accept":
                    continue
                g = simulate(empty, units, [c], "combined")
                precision = score(g, units, annotations)["precision"]
                labels[arm][c["id"]] = {None: "标注外", "0/1": "未命中", "1/1": "命中"}[
                    precision
                ]
    return labels


def priority(target):
    labels = load(target / "strict.json")
    for arm in ARMS:
        for row in read_csv(target / arm / "review.csv"):
            if row["处理"] == "优先复核":
                yield {
                    "开关": arm,
                    "复核编号": review_id(row),
                    "严格评分": labels[arm][row["候选"]],
                    **row,
                }


def export_priority(target):
    with (target / "优先复核.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["开关", "复核编号", "开发复核", "依据", "严格评分", *FIELDS]
        )
        writer.writeheader()
        writer.writerows(priority(target))


def check_review(target, *, require_complete=False):
    rows = read_csv(target / "优先复核.csv")
    current = list(priority(target))
    if [
        {k: r[k] for k in ("开关", "复核编号", "严格评分", *FIELDS)} for r in rows
    ] != current:
        raise ValueError("逐条复核与模型提议不一致")
    notes = {}
    for row in rows:
        key = row["复核编号"]
        label = (row["开发复核"], row["依据"])
        if (require_complete or any(label)) and (
            label[0] not in {"支持", "待核", "错误", "重复"} or not label[1].strip()
        ):
            raise ValueError("开发复核或依据缺失")
        if key in notes and label != notes[key]:
            raise ValueError("相同提议出现不同的开发复核意见")
        notes[key] = label
    return {a: Counter(r["开发复核"] for r in rows if r["开关"] == a) for a in ARMS}


def archive(folder, target):
    pair = load(folder / "pair.json")
    if pair["segments"] != 59:
        raise ValueError("实验未完成")
    target.mkdir(parents=True, exist_ok=False)
    for arm in ARMS:
        proposals = read_jsonl(folder / arm / "proposals.jsonl")
        tables = {r["key"]: r["table"] for r in proposals}
        if fingerprint(tables) != load(folder / arm / "run.json")["table_hash"]:
            raise ValueError("原文片段表摘要变化")
        assist_report.archive(folder / arm, target / arm, WORK / "T-028-p0-live.json")
    summary, cases = compare(target)
    export_cases(target, cases)
    save(target / "strict.json", label_priorities(folder))
    export_priority(target)
    save(target / "comparison.json", summary)
    save(target / "pair.json", pair)
    save(target / "rescue.json", rescue(folder, cases))
    print(summary)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description="核对两组逐句请求、推理 token、时延和严格评分"
    )
    cli.add_argument("folder", type=Path)
    cli.add_argument("target", type=Path, nargs="?")
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    if args.verify:
        summary, _ = compare(args.folder)
        if summary != load(args.folder / "comparison.json"):
            raise ValueError("汇总与归档不符")
        print(
            "核验通过",
            summary["segments"],
            summary["matched_requests"],
            check_review(args.folder, require_complete=True),
        )
    elif args.target:
        archive(args.folder, args.target)
    else:
        cli.error("需要输出目录或 --verify")
