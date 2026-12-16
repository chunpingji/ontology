"""Generate a self-contained, keyboard-accessible local drill-down from the archived run."""

import argparse
from collections import defaultdict
from html import escape
from pathlib import Path
from string import Template

from backend.documents import SAMPLE, digest, read_units

from .propose import load
from .selection import BOUNDARY
from .thinking import ARMS
from .thinking_report import check_review, compare
from .verify import read_csv

LABELS = {"off": "关闭", "on": "开启"}
ERRORS = {
    "schema": "结构错误",
    "incomplete": "未完整结束",
    "refusal": "拒答",
    "ambiguous": "引用位置不唯一",
    "not_in_source": "引用不在原句",
    "overlap": "主谓宾区间重叠",
    "empty": "引用为空",
    "missing_content": "缺少响应正文",
    "polarity_modality_condition_or_measurement": "极性、语气、条件或测量不同",
}


def bars(info, summaries):
    ceiling = max(1, max(info[a]["model_seconds"] for a in ARMS))
    for a in ARMS:
        q, d = (summaries[a][k]["seconds"] for k in ("qwen", "decider"))
        yield f"""<div class="bar-label"><strong>Thinking {LABELS[a]}</strong><span>{q + d:,.2f} 秒</span></div>
<div class="bar" role="img" aria-label="{LABELS[a]}时发现耗时 {q:.2f} 秒，四问耗时 {d:.2f} 秒">
<span class="discover" style="width:{100 * q / ceiling:.4f}%"></span><span class="judge" style="width:{100 * d / ceiling:.4f}%"></span></div>
<p class="note">发现 {q:,.2f} 秒 · 四问 {d:,.2f} 秒 · 每句中位数 {info[a]["segment_p50"]:.2f} 秒</p>"""


def token_chart(info, summaries):
    limit = max(1, max(summaries[a]["qwen"]["out_tokens"] for a in ARMS))
    for a in ARMS:
        answer, reasoning = (
            info[a][key] for key in ("other_output_tokens", "reasoning_tokens")
        )
        yield f"""<div class="tokens"><span>{LABELS[a]}</span>
<div class="bar" role="img" aria-label="非推理 {answer:,}，推理 {reasoning:,} tokens">
<span class="answer" style="width:{100 * answer / limit:.4f}%"></span><span class="reasoning" style="width:{100 * reasoning / limit:.4f}%"></span></div>
<span>{answer + reasoning:,}</span></div>"""


def metrics(info, summaries, reviews):
    values = []
    for a in ARMS:
        s = summaries[a]
        strict = s["scores"]["sample_union"]["combined"]
        priority = s["review"].get("优先复核", 0)
        values.append(
            {
                "首次合规": f"{info[a]['first_valid']}/{info['segments']}",
                "含重试合规": f"{info[a]['primary_valid']}/{info['segments']}",
                "合法空结果（句）": str(s["states"].get("empty", 0)),
                "原文可定位": f"{s['aligned']}/{s['raw']}",
                "严格命中": strict["recall"],
                "严格精确率": strict["precision"],
                "优先复核": str(priority),
                "开发复核支持": str(reviews[a].get("支持", 0))
                if "" not in reviews[a]
                else "待核",
                "推理 token": f"{info[a]['reasoning_tokens']:,}",
            }
        )
    for k in values[0]:
        yield f'<tr><th scope="row">{k}</th><td>{values[0][k]}</td><td>{values[1][k]}</td></tr>'


def row_html(row, note):
    reason = row["原因"]
    status = row["处理"]
    if reason:
        status += " · " + ERRORS.get(reason, reason)
    claim = " → ".join(row[k] for k in ("主语", "谓词", "宾语")) if row["谓词"] else ""
    pieces = [row["极性"], row["语气"]]
    for k in ("条件", "限定"):
        if row[k]:
            pieces.append(k + " " + row[k])
    if row["段内区间"]:
        pieces.append(row["段内区间"])
    if note and note["开发复核"]:
        status = "开发复核 · " + note["开发复核"]
    if note:
        status += " · 严格评分 " + note["严格评分"]
    parts = [
        f"<strong>{escape(claim)}</strong>" if claim else "",
        f'<div class="note">{escape(" · ".join(filter(None, pieces)))}</div>'
        if any(pieces)
        else "",
        f'<div class="note">{escape(status)}</div>',
    ]
    if note and note["依据"]:
        parts.append(f"<p>{escape(note['依据'])}</p>")
    return "<li>" + "".join(parts) + "</li>"


def details(arm, case, rows, notes):
    priority, other = [], []
    for r in rows:
        dest = priority if r["处理"] == "优先复核" else other
        dest.append(row_html(r, notes.get((arm, r["候选"]))))
    title = f"<h3>Thinking {LABELS[arm]} · 优先复核 {len(priority)} 条</h3>"
    detail = f"""<p class="note">发现 {case["qwen_s"]:.2f} 秒 · 四问 {case["decider_s"]:.2f} 秒</p>
<p class="note">发现请求 {case["attempts"]} 次 · 输出 {case["output"]:,} · 推理 {case["reasoning"]:,}</p>"""
    if priority:
        detail += "<ul>" + "".join(priority) + "</ul>"
    if other:
        detail += f'<details class="more"><summary>其他候选与诊断 {len(other)} 条</summary><ul>{"".join(other)}</ul></details>'
    if not rows:
        detail += "<p>返回空数组</p>"
    return "<div>" + title + detail + "</div>"


def entry(key, text, cases, rows, notes):
    summary = []
    arms = []
    for a in ARMS:
        c = cases[a][key]
        status = "首次通过" if c["first"] == "ok" else "重试通过"
        if c["last"] != "ok":
            status = ERRORS.get(c["last"], c["last"])
        if c["supplement"] and c["supplement"] != "ok":
            status += " · 补充失败"
        if c["discovery"] == "empty":
            status += " · 空数组"
        risk = (
            ' class="bad"'
            if c["last"] != "ok" or c["supplement"] not in (None, "ok")
            else ""
        )
        summary.append(
            f'<span class="metric"><span class="mobile">{LABELS[a]}</span><span{risk}>{escape(status)}</span><span class="time">{c["model_s"]:.2f} 秒</span></span>'
        )
        arms.append(details(a, c, rows[a, key], notes))
    return f"""<details class="case"><summary class="line">
<span class="seq">{escape(key)}</span>{"".join(summary)}
<span class="num"><span class="mobile">开启推理 token </span>{cases["on"][key]["reasoning"]:,}</span>
</summary><div class="detail"><p class="quote">{escape(text)}</p><div class="arms">{"".join(arms)}</div></div></details>"""


def render(target):
    info, cases = compare(target)
    if info != load(target / "comparison.json"):
        raise ValueError("汇总与运行记录不符")
    counts = check_review(target)
    notes = {(r["开关"], r["候选"]): r for r in read_csv(target / "优先复核.csv")}
    summaries = {a: load(target / a / "summary.json") for a in ARMS}
    content = SAMPLE.read_bytes()
    if any(s["run"]["digest"] != digest(content) for s in summaries.values()):
        raise ValueError("样例原文摘要变化")
    texts = {u.code: u.text for u in read_units(SAMPLE.name, content)}
    rows = defaultdict(list)
    for arm in ARMS:
        for r in read_csv(target / arm / "review.csv"):
            rows[arm, r["出处"]].append(r)
    cards = []
    for key in cases["off"]:
        unit, offset = key.split("_")
        text = BOUNDARY.split(texts[unit][int(offset) :], maxsplit=1)[0]
        if any(r["原文"] != text for arm in ARMS for r in rows[arm, key]):
            raise ValueError("原文位置不一致")
        cards.append(entry(key, text, cases, rows, notes))
    template = Template(Path(__file__).with_suffix(".html").read_text("utf8"))
    html = template.substitute(
        bars="".join(bars(info, summaries)),
        tokens="".join(token_chart(info, summaries)),
        metrics="".join(metrics(info, summaries, counts)),
        entries="".join(cards),
    )
    (target / "index.html").write_text(html, encoding="utf8")
    print("片段", len(cards), "优先复核", len(notes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="由归档数据生成逐句开关对照")
    parser.add_argument("folder", type=Path)
    render(parser.parse_args().folder)
