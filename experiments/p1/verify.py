"""Check the archived P1 measurements and reviews without the workbench or model services."""

import csv
from collections import Counter
from math import isclose

from backend.documents import ROOT, digest
from evaluate_relations import EXAMPLES

from .propose import T028, load


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify(root):
    audit = read_csv(root / "候选复核.csv")
    if len({(r["方案"], r["候选"]) for r in audit}) != len(audit):
        raise ValueError("复核清单含重复行")
    if any(
        r["开发复核"] not in {"支持", "待核", "重复", "错误"} or not r["依据"]
        for r in audit
    ):
        raise ValueError("复核结果或依据缺失")
    total, seconds = Counter(), 0.0
    for arm, batch, column in (
        ("v1", "v1", "单问"),
        ("v2", "v2", "单问"),
        ("v2-split", "v2", "四问"),
        ("prose", "prose", "四问"),
    ):
        folder = root / arm
        data = load(folder / "summary.json")
        if data["p0"]["sample"] != T028:
            raise ValueError("基线不同")
        for name, expected in data["discovery"]["annotations"].items():
            if digest((EXAMPLES / name).read_bytes()) != expected:
                raise ValueError(f"{name} 不再匹配本次评测")
        requests = read_csv(folder / "requests.csv")
        observed = [r for r in audit if r["方案"] == batch]
        proposals = [
            r["batch"]
            for r in requests
            if r["stage"] == "decider" and r["attempt"] == "1"
        ]
        if proposals != [r["候选"] for r in observed]:
            raise ValueError(f"{arm} 候选与复核表不一致")
        if arm == "v2-split":
            a = load(root / "v2/summary.json")
            if (
                data["judge"]["evidence"] != a["judge"]["evidence"]
                or data["discovery"] != a["discovery"]
            ):
                raise ValueError("四问和单问使用了不同输入")
        for stage in {r["stage"] for r in requests}:
            rows = [r for r in requests if r["stage"] == stage]
            cost = sum(float(r["seconds"]) for r in rows)
            p = data["performance"]["all"][stage]
            if not isclose(p["seconds"], cost) or p["attempts"] != len(rows):
                raise ValueError(f"{arm} {stage} 计时或请求数量不一致")
            if arm != "v2-split" or stage != "qwen":
                total[stage] += len(rows)
                seconds += cost
        sample = [r for r in observed if r["候选"].startswith("sample:")]
        if (
            Counter(r[column] for r in sample)
            != data["candidates"]["sample"]["decisions"]
        ):
            raise ValueError(f"{arm} 候选裁决计数不一致")
        kept = [r for r in sample if r[column] == "accept" and not r["本地拦截"]]
        if len(kept) != data["candidates"]["sample"]["simulated_additions"]["combined"]:
            raise ValueError(f"{arm} 模拟新增计数不一致")
        print(arm, len(kept), dict(Counter(r["开发复核"] for r in kept)))
    print("模型请求", sum(total.values()), dict(total), round(seconds, 2), "秒")


if __name__ == "__main__":
    verify(ROOT / "outputs/p1")
