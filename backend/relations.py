"""Precision-oriented rules for mentions and assertions in a single text unit."""

import re

VERSION = "v2"
RULES = {
    "用于促进": r"(?:用于|来)?促进(?!剂|作用)|\b(?:promotes?|enhances?)\b",
    "抑制": r"抑制(?!剂|作用)|\binhibits?\b",
    "包含": r"包含|包括|含有|\b(?:contains?|includes?)\b",
    "属于": r"属于|\bis a(?:n)?\b",
    "导致": r"导致|引起|诱发|\bcauses?\b",
    "用于治疗": r"用于治疗|\bis used to treat\b",
    "用于预防": r"用于预防|\bis used to prevent\b",
    "表格属性": "",
}

# Numeric entities in prose can be valuable observations, but cannot stand in
# for products or concepts on either side of a verb.
MEASURE_LABELS = {
    "CARDINAL",
    "ORDINAL",
    "MONEY",
    "PERCENT",
    "QUANTITY",
    "DATE",
    "TIME",
}
MISSING = re.compile(
    r"(?:N/?A|n\.d\.|null|none|无|不适用|未提供|暂无|未知|待定|略|同上|[Xx]{2,})",
    re.IGNORECASE,
)
UNIT = r"(?:%|％|倍|岁|次|片|支|天|周|年|个月|小时|(?:[kcmμµun]?g|[mμµu]?l|mmol|iu|h)(?:/[\wμµ]+)*)"
MEASURE = re.compile(
    rf"([<>≤≥±~约+]?\s*[-−]?\d[\d.,/：:~\-–—]*)\s*({UNIT})?", re.IGNORECASE
)


def meaningful(text):
    word = text.strip()
    return bool(
        re.search(r"[A-Za-z\u3400-\u9fff]", word)
        and not MISSING.fullmatch(word)
        and not MEASURE.fullmatch(word)
    )


def resolve(word, ids, definitions, records):
    if len(ids) == 1:
        return next(iter(ids))
    if definitions.get(word) in ids:
        return definitions[word]
    # Only collapse a duplicate for linking when the others are bare imports
    # of the same canonical name. Never decide between two real senses by ID.
    if not ids or any(records[k]["name"] != word for k in ids):
        return None
    defined = [
        k for k in ids if records[k].get("definition", "").strip() not in ("", word)
    ]
    if len(defined) == 1 and all(
        k == defined[0]
        or (
            records[k].get("derived_from")
            and not records[k].get("en")
            and not records[k].get("forms")
        )
        for k in ids
    ):
        return defined[0]
    return None


# An intervening verb, noun or clause must not be jumped over in search of
# a convenient dictionary match. Keep the modifiers for polarity and modality.
MODIFIERS = re.compile(
    r"(?:[ \t]|主要|也|还|均|能|可(?!能)|可能|会|或许|可以|或可|很可能|一般|通常|"
    r"能够|直接|显著|有效|明显|部分|并非|无法|并|未|不|曾|已|将|的确|"
    r"\b(?:may|might|can|could|does|do|did|not|never|also|directly|significantly)\b)*",
    re.IGNORECASE,
)
NEGATIVE = re.compile(r"并非|无法|未|不|\b(?:not|never)\b", re.IGNORECASE)
POSSIBLE = re.compile(r"可能|或许|或可|\b(?:may|might|could)\b", re.IGNORECASE)
JOIN = re.compile(r"\s*(?:、|以及|与|和|及|\band\b)\s*", re.IGNORECASE)
OBJECT_PREFIX = re.compile(
    r"\s*(?:(?:动物|患者|机体)?出现|以下|下列|多种|一种|多种不同的|(?:the|an?)\s+)?\s*",
    re.IGNORECASE,
)


def _outer_mentions(local):
    """Keep nested concepts searchable, but select a whole argument per phrase."""
    outer = []
    for m in local:  # sorted by start, then longest first
        if outer and m["end"] <= outer[-1]["end"]:
            continue
        outer.append(m)
    return outer


def _objects(text, right, start, local):
    # In “促进药物的经皮吸收”, the argument is the head 经皮吸收.
    # A later dictionary can add “药物” or even the complete modified phrase.
    prefix = OBJECT_PREFIX.match(text, start)
    start = prefix.end()
    if not right:
        return
    first = right[0]
    limit = right[-1]["end"]
    modifier = re.match(r"[^，,。；;！？、\s的]{1,12}的", text[start:limit])
    if modifier:
        boundary = start + modifier.end()
        head = next(
            (m for m in local if m["start"] == boundary and m["end"] <= limit), None
        )
        if head:
            first, start = head, boundary
    if first["start"] != start:
        return
    yield first
    end = first["end"]
    for m in right:
        if m["start"] < end:
            continue
        if not JOIN.fullmatch(text[end : m["start"]]):
            return
        yield m
        end = m["end"]


def is_question(text):
    return bool(re.search(r"[？?]|是否|能否|可否|吗[。！]?$", text.rstrip()))


def assertions(doc, local, rule_patterns, eid, *, exclude_questions=False):
    text = doc.text
    outer = _outer_mentions(local)
    for sent in doc.sents:
        if exclude_questions and is_question(sent.text):
            continue
        candidates = [
            m
            for m in outer
            if sent.start_char <= m["start"] and m["end"] <= sent.end_char
        ]
        if len(candidates) < 2:
            continue
        for label, pattern in rule_patterns:
            for match in pattern.finditer(text, sent.start_char, sent.end_char):
                a, b = match.span()
                if any(m["start"] < b and a < m["end"] for m in candidates):
                    continue
                subject = next((m for m in reversed(candidates) if m["end"] <= a), None)
                if not subject or (subject["choices"] and not subject["concept"]):
                    continue
                gap = text[subject["end"] : a]
                if label in ("用于治疗", "用于预防"):
                    gap = gap.lstrip("，, ")
                if len(gap) > 40 or not MODIFIERS.fullmatch(gap):
                    continue
                if label == "导致" and not any(
                    t.dep_ == "nsubj"
                    and a <= t.head.idx < b
                    and subject["start"] <= t.idx < subject["end"]
                    for t in sent
                ):
                    continue
                right = [m for m in candidates if m["start"] >= b]
                modality = "推测" if POSSIBLE.search(gap) else "陈述"
                if re.search(
                    r"(?:拟|计划|准备)[^。；，,;]{0,16}$",
                    text[sent.start_char : a].rstrip("，, "),
                ):
                    modality = "计划"
                for obj in _objects(text, right, b, local):
                    if (
                        obj["choices"]
                        and not obj["concept"]
                        or obj["node"] == subject["node"]
                    ):
                        continue
                    yield dict(
                        subject=subject["node"],
                        predicate=label,
                        object=obj["node"],
                        subject_mention=subject["id"],
                        object_mention=obj["id"],
                        predicate_start=a,
                        predicate_end=b,
                        evidence=eid,
                        polarity="否定" if NEGATIVE.search(gap) else "肯定",
                        modality=modality,
                    )
