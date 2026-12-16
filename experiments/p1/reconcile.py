"""Compare source occurrences, never normalized names alone. The P0 graph stays immutable."""

import re

from .ground import guard
from .selection import overlaps, pred


def span(item):
    return (item["start"], item["end"]) if item else None


def conditions(row):
    return row.get("conditions") or ([row["condition"]] if row.get("condition") else [])


def offsets(items):
    return tuple(sorted({span(item) for item in items}))


def context(row):
    thresholds = offsets(
        q
        for q in row.get("qualifiers", [])
        if re.search(r"[<>≤≥]|超过|至少|低于|不低于|\d", q["text"])
    )
    return (
        row["polarity"],
        row["modality"],
        offsets(conditions(row)),
        offsets(row.get("measurements", [])),
        thresholds,
    )


def core(row):
    return span(row["subject"]), pred(row), span(row["object"])


def signature(row):
    return (
        row["corpus_version"],
        row["evidence"],
        core(row),
        context(row),
        offsets(row.get("qualifiers", [])),
    )


def nested(a, b):
    return bool(
        a and b and (a[0] <= b[0] < b[1] <= a[1] or b[0] <= a[0] < a[1] <= b[1])
    )


def extent(row):
    return {
        i
        for a, b in (*core(row), *offsets(row.get("qualifiers", [])))
        for i in range(a, b)
    }


def compare(row, old, *, against_p0=True):
    if (row["corpus_version"], row["evidence"]) != (
        old["corpus_version"],
        old["evidence"],
    ):
        return None
    if any(
        (item.get(k) or {}).get("evidence", item["evidence"]) != item["evidence"]
        for item in (row, old)
        for k in ("subject", "object")
    ):
        return None
    s, p, o = core(row)
    a, b, c = core(old)
    if not overlaps(p, b):
        # A nested event ("导致动物出现…") must not be counted twice
        # solely because the surface verb and actor were both re-cut.
        if (
            nested(o, c)
            and b[1] <= s[0] < s[1] <= p[0]
            and p[1] <= o[0]
            and p[0] - b[1] <= 8
            and row["predicate"] in ("出现", "发生", "产生")
            and old["predicate"] in ("导致", "引起", "造成")
        ):
            return "possible_duplicate", "embedded_event"
        return None
    if nested(s, c) and nested(o, a):
        return "conflict", "direction"
    # A role noun such as 病原 can move out of 主要病原包括. Link to the
    # event only when both the head and that specific object are anchored.
    shifted = (
        o == c and b[0] <= s[0] < s[1] <= p[0] and p[1] == b[1] and a and a[1] <= b[0]
    )
    same = nested(s, a) and nested(o, c)
    if (
        against_p0
        and old.get("status") == "pending"
        and (not a or nested(s, a))
        and (not c or nested(o, c))
    ):
        return "pending", "p0_review"
    if not same and not shifted:
        # E.g. 产生刺激 → 皮肤 vs 产生 → 刺激, 对皮肤.
        if nested(s, a) and (nested(b, o) or nested(p, c)):
            return "possible_duplicate", "predicate_argument"
        return None
    if context(row) != context(old):
        return "conflict", "polarity_modality_condition_or_measurement"
    if signature(row) == signature(old):
        return "duplicate", "exact"
    if shifted:
        if row["subject"]["text"] in {"病原", "主要病原", "成分", "活性成分", "组分"}:
            return "covered", "role_inside_predicate"
        return "possible_duplicate", "role_shift"
    if extent(row) == extent(old):
        return "covered", "modifier_boundary"
    return "possible_duplicate", "bounds_or_qualifiers"


def local_problem(c, seg):
    if len(conditions(c)) > 1:
        return "multiple_conditions"
    s, o = c["subject"]["text"], c["object"]["text"]
    p = c["predicate"]
    if re.fullmatch(
        r"(?:本|此|该|上|下)(?:次|轮|期|阶段)|(?:临床上|一般|通常|目前|同时|因此|往往|经常|有时|可能|可以|容易|也|还|能|可|会|其中|此外|另外|并且|同样)+",
        s,
    ):
        return "adverbial_subject"
    if p in {"是", "为", "属于"} and c["subject"]["start"] >= c["predicate_end"]:
        return "copula_direction"
    if any(
        v
        in {
            "病原",
            "主要病原",
            "成分",
            "活性成分",
            "组分",
            "目标",
            "结果",
            "方面",
            "各种体内外",
            "我们",
            "我方",
            "这",
            "该产品",
            "病",
            "问题",
            "等问题",
        }
        or v.endswith("的")
        for v in (s, o)
    ):
        return "incomplete_argument"
    after = seg["text"][c["object"]["end"] - seg["offset"] :]
    if after.startswith(("率", "比", "量", "指数")) and not o.endswith(
        ("率", "比", "量", "指数")
    ):
        return "truncated_object"
    if c["polarity"] == "否定" and re.match(r"(?:、[^。；，]{1,20})?等问题", after):
        return "negation_scope"
    if p in ("导致", "引起", "造成") and after.startswith(("出现", "发生")):
        return "incomplete_event"
    between = seg["text"][
        c["subject"]["end"] - seg["offset"] : c["predicate_start"] - seg["offset"]
    ]
    if p in ("导致", "引起", "造成", "出现") and re.search("[，,；;]", between):
        return "causal_chain"
    if (
        p in ("递增", "递减", "上升", "下降", "增加", "减少", "降低")
        and o in {"数量", "比例", "价格", "剂量"}
        and c["object"]["end"] <= c["predicate_start"]
    ):
        return "intransitive"
    if p in {"亡", "死亡", "存在着", "是由", "属于的", "小", "大", "广"} or re.search(
        r"^(?:主要)?(?:对|通过|根据|结合|相较于)|(?:对|拟)$", s
    ):
        return "argument_role"
    if any(m in p for m in ("未", "不", "计划", "拟")) or p.startswith(("无", "没有")):
        return "modifier_in_predicate"
    left = seg["text"][: c["predicate_start"] - seg["offset"]]
    if p.startswith("进行") and re.search(
        r"(?:^|[，,])(?:因此|主要)?对[^，,。]*$", left
    ):
        return "missing_agent"
    if re.search(
        r"(?:可|可能|容易|通常|有时|易于|\b(?:may|can|could)\s*)$", left, re.IGNORECASE
    ) and not any(
        q["end"] == c["predicate_start"]
        or q["end"] == len(left.rstrip()) + seg["offset"]
        for q in c["qualifiers"]
    ):
        return "missing_qualifier"
    if re.search(r"(?:没有|不曾|并非|未能)$", left) and c["polarity"] != "否定":
        return "negation"
    if c["polarity"] == "否定" and not re.search(
        r"无|不|未|没有|不可|\b(?:not|never|no)\b", left, re.IGNORECASE
    ):
        return "negation"
    if c["modality"] == "计划" and not re.search(
        r"拟|计划|准备|打算|\b(?:plans?|intend\w*)\b", left, re.IGNORECASE
    ):
        return "plan"
    if re.search(
        r"(?:如果|仅当|前提下|条件下|超过\d|不[^，。；]{2,8}会$)[^。；]*$", left
    ) and not conditions(c):
        return "missing_condition"
    if re.search(r"(?:[<>≤≥]|超过|低于|高于)\s*\d", seg["text"]):
        return "threshold"
    return guard(c, seg)


def reconcile(seg, rows):
    """Preserve each raw proposal. Only distinct locally eligible rows reach Decider."""
    existing = [c for c in seg["prior"] if c["status"] in ("accepted", "pending")]
    representatives = []
    for c in rows:
        if c.get("kind") == "invalid":
            continue
        c.update(
            sources=[c["method"]],
            kind="novel",
            status="pending",
            guard=local_problem(c, seg),
        )
        for old in existing:
            match = compare(c, old)
            if not match:
                continue
            kind, reason = match
            c.update(
                kind=kind,
                reason=reason,
                prior=old["id"],
                sources=list(dict.fromkeys([*old["sources"], c["method"]])),
            )
            break
        if c["kind"] != "novel":
            continue
        matches = [(old, compare(c, old, against_p0=False)) for old in representatives]
        for old, match in matches:
            if not match:
                continue
            kind, reason = match
            if kind == "conflict":
                # Mark both sides before dispatch, regardless of proposal order.
                old.update(kind="conflict", reason=reason, conflict=c["id"])
                c.update(kind="conflict", reason=reason, conflict=old["id"])
            elif c["kind"] == "novel":
                c.update(kind=kind, reason=reason, prior=old["id"])
                if kind in ("duplicate", "covered"):
                    old["sources"] = list(
                        dict.fromkeys([*old["sources"], *c["sources"]])
                    )
                elif kind == "possible_duplicate" and old["kind"] == "novel":
                    old.update(kind=kind, reason=reason)
        if c["kind"] not in ("duplicate", "covered"):
            representatives.append(c)
        if c["kind"] == "novel" and c["guard"]:
            c.update(kind="guarded", reason=c["guard"])
    return rows
