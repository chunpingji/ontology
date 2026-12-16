"""Ground model text in one sentence. The result is an experiment ledger, never a graph."""

import itertools
import re
from collections import defaultdict

from backend.relation_candidates import fragment


def locate(value, seg):
    # Accept an explicit occurrence, never infer the nearest repeated mention.
    nth = None
    if isinstance(value, list) and len(value) == 2:
        value, nth = value
        if type(nth) is not int or nth < 1:
            raise ValueError("occurrence")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("empty")
    text = seg["text"]
    starts = [m.start() for m in re.finditer("(?=" + re.escape(value) + ")", text)]
    if not starts or (nth and nth > len(starts)):
        raise ValueError("not_in_source")
    if nth is None and len(starts) > 1:
        raise ValueError("ambiguous")
    start = starts[(nth or 1) - 1]
    span = fragment(text, (start, start + len(value)))
    for k in ("start", "end"):
        span[k] += seg["offset"]
    return span


def ground(row, batch):
    if not isinstance(row, list) or len(row) != 8:
        raise ValueError("schema")
    key, s, p, o, polarity, modality, qualifiers, condition = row
    if not isinstance(key, str) or key not in batch:
        raise ValueError("foreign_id")
    if (
        polarity not in ("肯定", "否定")
        or modality not in ("陈述", "计划", "条件", "测量", "观察")
        or not isinstance(qualifiers, list)
    ):
        raise ValueError("schema")
    seg = batch[key]
    s, p, o = [locate(v, seg) for v in (s, p, o)]
    if any(not re.search(r"[^\W_]", item["text"]) for item in (s, o)):
        raise ValueError("symbol")
    spans = sorted((i["start"], i["end"]) for i in (s, p, o))
    if any(right > left for (_, right), (left, _) in itertools.pairwise(spans)):
        raise ValueError("overlap")
    return {
        "unit": seg["unit"],
        "segment": key,
        "subject": s,
        "object": o,
        "predicate": p["text"],
        "predicate_start": p["start"],
        "predicate_end": p["end"],
        "polarity": polarity,
        "modality": modality,
        "qualifiers": [locate(q, seg) for q in qualifiers],
        "condition": None if condition in ("", [""]) else locate(condition, seg),
    }


def overlaps(a, b):
    return a and b and a["start"] < b["end"] and b["start"] < a["end"]


def compare(item, prior):
    """Match a prior predicate at the same position, including boundary variants."""
    for old in prior:
        if (
            "predicate_start" not in old
            or old["unit"] != item["unit"]
            or item["predicate_start"] >= old["predicate_end"]
            or old["predicate_start"] >= item["predicate_end"]
        ):
            continue
        if overlaps(item["subject"], old["object"]) and overlaps(
            item["object"], old["subject"]
        ):
            return "conflict", old["id"]
        if not all(
            overlaps(item[k], old[k])
            or (old.get("status") == "pending" and old[k] is None)
            for k in ("subject", "object")
        ):
            continue
        if old["status"] == "pending":
            return "pending", old["id"]
        if any(old[k] != item[k] for k in ("polarity", "modality")):
            return "conflict", old["id"]
        return "covered", old["id"]
    return "novel", None


def guard(item, seg):
    """Reasons to withhold a grounded proposal even if a model votes accept."""
    s, o = item["subject"]["text"], item["object"]["text"]
    p = item["predicate"]
    if not re.search(r"[^\W\d_]", p):
        return "symbol_or_comparator"
    if any(
        re.fullmatch(
            r"[\d.]+|[A-Z]|X{2,}|本品|其|这|该|它|此类.*|这些.*|it|they|this", v
        )
        or "本品" in v
        for v in (s, o)
    ):
        return "unresolved"
    if any("、" in v for v in (s, o)):
        return "enumeration"
    if item["modality"] in ("观察", "测量") or re.search(
        r"\b(?:NOA?EL|LD50)|mg/kg", seg["text"], re.IGNORECASE
    ):
        return "scope"
    if bool(item["condition"]) != (item["modality"] == "条件"):
        return "condition"
    start = item["predicate_start"] - seg["offset"]
    left = seg["text"][:start]
    if (
        re.search(
            r"(?:不|未|未曾|无法|无|不能|不再|\bnot(?:\s+\w+)?\s*)$",
            left,
            re.IGNORECASE,
        )
        and item["polarity"] != "否定"
    ):
        return "negation"
    if re.search(r"拟|计划|打算", left) and item["modality"] != "计划":
        return "plan"
    if re.search(r"(?:进而|继而|从而|甚至)$", left):
        return "chain"
    return None


def process(proposals, graphs, inputs):
    prior = {
        s: [
            c
            for c in g["relation_candidates"]
            if c["status"] in ("accepted", "pending")
        ]
        for s, g in graphs.items()
    }
    ledger, seen = [], defaultdict(set)
    for batch in proposals:
        source = batch["source"]
        data = {k: inputs[source][k] for k in batch["keys"]}
        for n, row in enumerate(batch["rows"] or []):
            item = {"source": source, "id": f"{source}:{batch['batch']}:{n}"}
            ledger.append(item)
            try:
                item.update(ground(row, data))
            except ValueError as e:
                item.update(kind="invalid", reason=str(e))
                continue
            kind, prior_id = compare(item, prior[source])
            signature = (
                item["unit"],
                item["predicate_start"],
                item["predicate_end"],
                *(
                    item[k][pos]
                    for k in ("subject", "object")
                    for pos in ("start", "end")
                ),
            )
            if signature in seen[source]:
                kind = "duplicate"
            seen[source].add(signature)
            item.update(
                kind=kind, prior=prior_id, guard=guard(item, data[item["segment"]])
            )
    return ledger
