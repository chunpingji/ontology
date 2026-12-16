"""Score a completed P1.1–1.3 run against the pinned T-028 development annotations."""

import argparse
import csv
from collections import Counter
from pathlib import Path

from backend.documents import SAMPLE, digest, read_units
from evaluate_relations import EXAMPLES, read_jsonl

from . import structured
from .metrics import hardware, performance, thinking_retries
from .propose import T028, WORK, fingerprint, load, save
from .reconcile import core
from .report import evaluation
from .review import FIELDS, records, safe
from .verify import read_csv


def verify_retries(rows, summary):
    """Check the recorded wire flags against each preceding failure, not just totals."""
    previous = {}
    for r in rows:
        key = (r["source"], r["batch"])
        prior = previous.get(key)
        if prior is None:
            if (
                r["attempt"] != 1
                or "retry_reason" in r
                or r.get("thinking") is not False
            ):
                raise ValueError("首请求必须关闭 Thinking")
        else:
            reason = prior.get("error")
            if (
                prior["attempt"] != 1
                or r["attempt"] != 2
                or not reason
                or reason == "refusal"
                or prior.get("status") in (400, 401, 403, 404, 422)
                or r.get("retry_reason") != reason
                or r.get("thinking") is not (reason in structured.THINKING_ERRORS)
            ):
                raise ValueError("重试次数、原因或 Thinking 开关不符")
        previous[key] = r
    if thinking_retries(rows) != summary["thinking_retries"]:
        raise ValueError("Thinking 重试汇总不符")
    if (
        sum(r["attempt"] == 1 and "error" not in r for r in rows)
        != summary["first_valid"]
        or sum("error" not in r for r in previous.values()) != summary["final_valid"]
    ):
        raise ValueError("首次或重试后合规数不符")


def check_source(graph, meta):
    if fingerprint(graph) != T028 or digest(SAMPLE.read_bytes()) != meta["digest"]:
        raise ValueError("评分仅适用 T-028 冻结原件")
    doc = meta["source"]
    if any(graph["documents"][doc][k] != meta[k] for k in ("digest", "corpus_version")):
        raise ValueError("语料版本或文档摘要变化")
    # task_docs.graph excludes export-only fields such as the version of the UI and task name.
    db = {
        k: graph[k]
        for k in (
            "nodes",
            "relations",
            "mentions",
            "evidence",
            "relation_candidates",
            "table_observations",
        )
    }
    db["documents"] = {
        doc: {
            k: graph["documents"][doc][k] for k in ("name", "digest", "corpus_version")
        }
    }
    if meta["graph"] not in (T028, fingerprint(db)):
        raise ValueError("P0 关系、提及或诊断版本不同")


def verify_anchors(results, units):
    texts = {u.code: u.text for u in units}
    ids = set()
    for seg in results:
        code, start = seg["key"].split("_")
        text = seg["text"]
        if int(start) != seg["offset"] or not texts[code].startswith(text, int(start)):
            raise ValueError("原句与原文不符")
        for c in seg["rows"]:
            if c["id"] in ids:
                raise ValueError("候选编号重复")
            ids.add(c["id"])
            if c["kind"] == "invalid":
                continue
            if (
                c["unit"] != code
                or c["segment"] != seg["key"]
                or c["status"] != "pending"
                or ("decision" in c) != (c["kind"] == "novel")
                or c["kind"] == "novel"
                and c["guard"]
            ):
                raise ValueError("候选状态或裁决范围不符")
            (_, p, _) = core(c)
            spans = [
                c["subject"],
                c["object"],
                {"start": p[0], "end": p[1], "text": c["predicate"]},
                *c["qualifiers"],
                *c["conditions"],
            ]
            for a in spans:
                i, j = a["start"] - int(start), a["end"] - int(start)
                if not 0 <= i < j <= len(text) or text[i:j] != a["text"]:
                    raise ValueError("候选原文定位不符")


def score_run(folder, graph):
    meta, summary = load(folder / "run.json"), load(folder / "summary.json")
    check_source(graph, meta)
    for k in ("proposals", "results"):
        if digest((folder / (k + ".jsonl")).read_bytes()) != summary[k + "_sha256"]:
            raise ValueError("原始运行结果已变更")
    results = read_jsonl(folder / "results.jsonl")
    plan = load(folder / "plan.json")
    if meta.get("propose_only") or [s["key"] for s in results] != [
        s["key"] for s in plan if not s["skip"]
    ]:
        raise ValueError("推理未完成或与触发清单不符")
    units = read_units(SAMPLE.name, SAMPLE.read_bytes())
    verify_anchors(results, units)
    ledger = [dict(c, source="sample") for seg in results for c in seg["rows"]]
    if Counter(c["kind"] for c in ledger) != summary["kinds"]:
        raise ValueError("候选分类数量不符")
    evaluated = evaluation({"sample": graph}, {"sample": units}, ledger, True)
    scores = {
        group: {
            arm: row["documents"]["sample"]
            for arm, row in by_arm.items()
            if arm in ("p0", "guarded", "combined")
        }
        for group, by_arm in evaluated.items()
    }
    proposals = read_jsonl(folder / "proposals.jsonl")
    counts = Counter(r["mode"] for p in proposals for r in p["records"])
    req = read_jsonl(folder / "requests.jsonl")
    for stage in ("qwen", "decider"):
        rows = [r for r in req if r["stage"] == stage]
        calculated = performance(rows)
        if any(v != summary[stage][k] for k, v in calculated.items()):
            raise ValueError(f"{stage} 调用记录和计时不一致")
        if stage == "qwen" and meta.get("thinking_on_failure"):
            verify_retries(rows, summary[stage])
        summary[stage]["first_valid"] = sum(
            r["attempt"] == 1 and "error" not in r for r in rows
        )
        summary[stage]["final_valid"] = calculated["calls"] - calculated["failures"]
    eligible = {c["id"] for c in ledger if c["kind"] == "novel"}
    if any(r["batch"] not in eligible for r in req if r["stage"] == "decider"):
        raise ValueError("四问请求超出本地筛选范围")
    summary.update(
        scores=scores,
        run=meta,
        methods=counts,
        raw=len(ledger),
        aligned=sum(c["kind"] != "invalid" for c in ledger),
        invalid=Counter(c["reason"] for c in ledger if c["kind"] == "invalid"),
        reasons=Counter(x for s in plan if not s["skip"] for x in s["reasons"]),
        annotations={
            name: digest((EXAMPLES / name).read_bytes())
            for name in (
                "relations-baseline.jsonl",
                "relations-p0.jsonl",
                "relations-p1.jsonl",
            )
        },
    )
    return summary


def archive(folder, target, graph_path):
    data = score_run(folder, load(graph_path))
    target.mkdir(parents=True, exist_ok=False)
    review = sorted(records(folder), key=lambda r: r["处理"] != "优先复核")
    data["review"] = Counter(r["处理"] for r in review)
    with (target / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for r in review:
            writer.writerow({k: safe(v) for k, v in r.items()})
    for name in ("requests.jsonl", "hardware.jsonl", "plan.json"):
        if (folder / name).stat().st_size:
            (target / name).write_bytes((folder / name).read_bytes())
    save(target / "summary.json", data)
    score = data["scores"]["sample_union"]["combined"]
    print(target, data["review"], score["recall"], score["precision"])


def verify_archive(folder):
    """Verify the archived measurements without loading the workbench, an NLP model or a remote API."""
    from .stability import summarize

    if (folder / "summary.json").is_file():
        verify_run(folder)
        return

    if summarize(folder / "stability") != load(folder / "stability/comparison.json"):
        raise ValueError("三轮对照记录不一致")
    reviewed = read_csv(folder / "优先复核.csv")
    kept = [r for r in read_csv(folder / "final/review.csv") if r["处理"] == "优先复核"]
    if [{k: r[k] for k in FIELDS} for r in reviewed] != kept or any(
        not r["核对依据"] or not r["开发复核"] for r in reviewed
    ):
        raise ValueError("开发复核与最终提议不一致")
    for old, new in (("initial", "replay"), ("confirm", "final")):
        if (
            load(folder / old / "summary.json")["proposals_sha256"]
            != load(folder / new / "summary.json")["proposals_sha256"]
        ):
            raise ValueError("回放的原始提议不一致")
    for name in ("initial", "replay", "cached", "confirm", "final"):
        verify_run(folder / name)


def verify_run(run):
    summary = load(run / "summary.json")
    for file, expected in summary["annotations"].items():
        if expected != digest((EXAMPLES / file).read_bytes()):
            raise ValueError("标注文件已变化")
    audit = read_csv(run / "review.csv")
    if (run / "优先复核.csv").is_file():
        reviewed = read_csv(run / "优先复核.csv")
        if [{k: r[k] for k in FIELDS} for r in reviewed] != [
            r for r in audit if r["处理"] == "优先复核"
        ] or any(
            r["开发复核"] not in {"支持", "待核", "错误", "重复"}
            or not r["依据"].strip()
            for r in reviewed
        ):
            raise ValueError("复核意见或依据与原候选不符")
    if (
        Counter(r["处理"] for r in audit) != summary["review"]
        or Counter(r["分类"] for r in audit if r["候选"]) != summary["kinds"]
    ):
        raise ValueError("复核记录与分类不一致")
    if Counter(r["四问建议"] for r in audit if r["四问建议"]) != summary["decisions"]:
        raise ValueError("四问计数不符")
    requests = (
        read_jsonl(run / "requests.jsonl") if (run / "requests.jsonl").is_file() else []
    )
    for stage in ("decider", "qwen"):
        rows = [r for r in requests if r["stage"] == stage]
        values = performance(rows)
        if stage == "qwen":
            if summary["run"].get("thinking_on_failure"):
                verify_retries(rows, summary[stage])
            hw = hardware(read_jsonl(run / "hardware.jsonl"), rows)
            # JSON object keys (device numbers) are strings on readback.
            if fingerprint(hw) != fingerprint(summary[stage]["host"]):
                raise ValueError("硬件汇总不符")
        else:
            eligible = {r["候选"] for r in audit if r["分类"] == "novel"}
            sent = {r["batch"] for r in rows}
            outcomes = summary[stage]["outcomes"]
            if (
                not sent <= eligible
                or len(sent) != sum(outcomes.get(key, 0) for key in ("ok", "failed"))
                or sum(outcomes.values()) != len(eligible)
            ):
                raise ValueError("四问候选清单不符")
        if any(v != summary[stage][k] for k, v in values.items()):
            raise ValueError("请求或计时汇总不符")
    print(run.name, len(requests), summary["review"].get("优先复核", 0))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description="T-028 开发标注离线评分并导出优先复核清单"
    )
    cli.add_argument("folder", type=Path)
    cli.add_argument("out", type=Path, nargs="?")
    cli.add_argument(
        "--verify", action="store_true", help="核对归档清单、调用成本和三轮对照"
    )
    cli.add_argument("--graph", type=Path, default=WORK / "T-028-p0-live.json")
    args = cli.parse_args()
    if args.verify:
        verify_archive(args.folder)
    elif args.out:
        archive(args.folder, args.out, args.graph)
    else:
        cli.error("需要输出目录或 --verify")
