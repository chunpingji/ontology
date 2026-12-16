"""Export a human-readable ledger. This module never creates or changes graph assertions."""

import csv
import json
from collections import Counter

from evaluate_relations import read_jsonl

from .reconcile import core

FIELDS = (
    "处理",
    "出处",
    "候选",
    "方法",
    "主语",
    "谓词",
    "宾语",
    "段内区间",
    "极性",
    "语气",
    "限定",
    "条件",
    "分类",
    "原因",
    "已有或关联候选",
    "来源",
    "四问建议",
    "论元",
    "方向",
    "语气核对",
    "范围",
    "原文",
    "未定位引用",
)
KINDS = {
    "invalid": "定位待核",
    "possible_duplicate": "疑似重复",
    "conflict": "冲突待核",
    "duplicate": "完全重复",
    "covered": "已有覆盖",
    "pending": "保留原待核",
    "guarded": "本地拦截",
}
VOTES = {"accept": "优先复核", "review": "需人工复核", "reject": "模型不建议"}


def safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def records(folder):
    results = read_jsonl(folder / "results.jsonl")
    proposals = read_jsonl(folder / "proposals.jsonl")
    for seg, proposal in zip(results, proposals, strict=True):
        if seg["key"] != proposal["key"]:
            raise ValueError("提议与处理记录不一致")
        base = {"出处": seg["key"], "原文": seg["text"]}
        for record in proposal["records"]:
            if record["reply"] is None:
                req = record["request"]
                yield base | {
                    "处理": "调用失败" if req["status"] == "failed" else "未处理",
                    "方法": record["mode"],
                    "原因": req.get("error", req["status"]),
                }
        for c in seg["rows"]:
            kind = c["kind"]
            row = base | {
                "候选": c["id"],
                "方法": c["method"],
                "分类": kind,
                "原因": c.get("reason") or c.get("guard") or "",
                "已有或关联候选": c.get("conflict") or c.get("prior"),
                "来源": " / ".join(c.get("sources", [])),
            }
            if kind == "invalid":
                yield row | {
                    "处理": KINDS[kind],
                    "未定位引用": json.dumps(c["raw"], ensure_ascii=False),
                }
                continue
            row.update(
                主语=c["subject"]["text"],
                谓词=c["predicate"],
                宾语=c["object"]["text"],
                段内区间="/".join(f"{a}-{b}" for a, b in core(c)),
                极性=c["polarity"],
                语气=c["modality"],
                限定=" / ".join(q["text"] for q in c["qualifiers"]),
                条件=" / ".join(q["text"] for q in c["conditions"]),
            )
            if kind == "novel":
                if c["check"]:
                    row.update(处理=VOTES[c["decision"]], 四问建议=c["decision"])
                    for key, label in (
                        ("arguments", "论元"),
                        ("direction", "方向"),
                        ("modality", "语气核对"),
                        ("scope", "范围"),
                    ):
                        row[label] = c["check"]["checks"][key]["choice"]
                else:
                    req = c["request"]
                    row.update(处理="四问未完成", 原因=req.get("error", req["status"]))
            else:
                row["处理"] = KINDS[kind]
            yield row


def export(folder):
    counts = Counter()
    with (folder / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for r in records(folder):
            writer.writerow({k: safe(v) for k, v in r.items()})
            counts[r["处理"]] += 1
    return counts
