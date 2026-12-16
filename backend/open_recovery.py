"""Conservative retries for clauses dropped by the strict Open IE pass.

Never change the tokenizer or the document. All offsets refer to the original
unit, including character boundaries that fall inside an incorrectly cut token.
"""

import re
from itertools import product

from . import secondary_phrases
from .open_relations import GAP, NOMINAL, SKIP, _trim, assertion, intent
from .quantities import AMOUNT, amount
from .relation_candidates import fragment
from .relations import NEGATIVE, is_question, meaningful

SENTENCE = re.compile(r"[^。；;！？!?\n]+[。；;！？!?]?")
CLAUSE = re.compile(r"[^。；;！？!?\n，,：:]+")
# These triggers recover a non-verb or a boundary *inside* a token. A
# dependency-backed verb outside this list can still be recovered below.
ACTION = re.compile(
    r"叮咬|咬伤|侵入|进入(?:到|至)?|迁移至|流入|抵达|到达|穿过|吸食|附着于|"
    r"寄生在|吸附在|具有|具备|引起|导致|诱发|损害|刺激|损伤|释放|分泌|"
    r"含有|包括|包含|抑制|促进|依赖于|作用于|结合于|转化为|转变为"
)
ADJUNCT = re.compile(
    r"(?:一定的|明显的|显著的|较强的|较大的|轻微的|严重的|潜在的|一种|一类)"
)
EFFECT = re.compile(
    r"(?:产生|造成|带来|发挥)(?:刺激|影响|作用|损害|损伤|危害|负担|压力|抑制|保护)$"
)
REFERENT = re.compile(
    r"(?:本品|本药|该产品|该制剂|该药物|其|它|它们|该物质|上述产品|这些产品)$"
)
PROPERTY = re.compile(
    r"(?P<s>本品|该产品|该制剂|其|(?:产品|制剂|药物|样品)\s*[A-Za-z甲乙丙丁0-9]+)"
    r"的?(?P<p>(?:活性成分|主要成分|有效成分|成分|组分|剂型)(?:包括|包含|含有|为|是|[：:]))[：:]?"
    r"\s*(?P<o>[^，,。；;！!？?\n]*)"
)
CODES = re.compile(r"[A-Z](?:\s*(?:、|和|及|与)\s*[A-Z])*")
OBSERVATION = re.compile(
    r"(?P<negative>未曾|并未|没有|未|无)(?P<p>出现|观察到|发现|检测到|观察|见)"
    r"(?P<o>[^，,。；;！？\n]{2,48})"
)
MEASURED = re.compile(
    r"(?P<attr>给药量|剂量|含量|浓度|体重|温度|压力|用量|(?:口服|皮肤)?(?:NOAEL|NOEL|LD50))\s*"
)
CONDITIONAL = re.compile(
    r"^(?:若|如果|如(?!下|表|图|上)|当(?!前)|假如|一旦|仅当|在.+条件下)|(?:情况下|条件下|时)$|^(?:if|when|unless)\b",
    re.IGNORECASE,
)
CONSEQUENCE = re.compile(
    r"[，,]\s*(?P<mod>可能|会|可|将|未|不)?(?P<p>引起|导致|诱发|出现|发生|造成)(?P<o>[^，,。；;！？\n]+)"
)
NAME_PART = re.compile(r"[\u3400-\u9fffa-zA-Z0-9_-]{1,24}")
BAD_PART = re.compile(
    r"^(?:而|如|其|本次|上述|等|有些|同时|如果|若|当|因此|常|还|对|在|从|将|已|未|不|有|也|和|及|与|可|进行|没|无)"
    r"|(?:表明|认为|显示|发现|证实|是否|建议|证明|并非|并未|不能|不会)"
    r"|[的了着]|(?:等|中|有|于|并|可|能|还|后|时|者|出现|可能|计划|用于|会)$"
)
NOMINAL_EDGES = {
    "compound:nn",
    "compound",
    "amod",
    "nmod:assmod",
    "nmod:poss",
    "case",
    "det",
}
COORD = re.compile(r"、|以及|和|及|与")
LOCATION = re.compile(r"在[\u3400-\u9fff]{2,12}[中内里上下]$")
QUANTIFIER = re.compile(r"一种|一类")


def property_codes(text):
    """Explicit codes in an attribute list cannot be global abbreviations."""
    for m in PROPERTY.finditer(text):
        if CODES.fullmatch(m["o"].strip()):
            for code in re.finditer("[A-Z]", m["o"]):
                yield (m.start("o") + code.start(), m.start("o") + code.end())


def _properties(text, first, last, trace):
    for m in PROPERTY.finditer(text, first, last):
        a, b = _trim(text, *m.span("o"))
        raw = text[a:b]
        if not meaningful(raw) or re.fullmatch(r"[.·…_—\s]+", raw):
            trace.record(
                "missing_object",
                "属性缺少原文取值",
                m.span("p"),
                m.span("s"),
                source="属性",
                attempted_object=raw,
            )
            continue
        if CODES.fullmatch(raw):
            objects = [(a + x.start(), a + x.end()) for x in re.finditer("[A-Z]", raw)]
        elif NAME_PART.fullmatch(raw) and not BAD_PART.search(raw):
            objects = [(a, b)]
        else:
            trace.record(
                "attribute",
                "属性取值边界待核",
                m.span("p"),
                m.span("s"),
                (a, b),
                status="pending",
                source="属性",
            )
            continue
        for obj in objects:
            if REFERENT.fullmatch(m["s"]):
                trace.record(
                    "reference",
                    "所指产品待核",
                    m.span("p"),
                    m.span("s"),
                    obj,
                    source="属性",
                    status="pending",
                    polarity="肯定",
                    modality="陈述",
                )
            else:
                yield _proposal(text, m.span("s"), m.span("p"), obj, "", "属性")


def _events(text, first, last, trace):
    for m in OBSERVATION.finditer(text, first, last):
        context = fragment(text, (first, m.start()))
        trace.record(
            "observation",
            "否定事件的研究对象与范围待核",
            m.span("p"),
            obj=m.span("o"),
            source="事件",
            status="pending",
            polarity="否定",
            modality="观察",
            qualifiers=[x for x in (context, fragment(text, m.span("negative"))) if x],
        )
    for m in MEASURED.finditer(text, first, last):
        value = AMOUNT.match(text, m.end(), last)
        if not value:
            continue
        measure = amount(value)
        p = value.span("operator") if value["operator"] else m.span("attr")
        follow = CONSEQUENCE.match(text, value.end(), last)
        threshold = measure["operator"] in {">", "<", ">=", "<="}
        if follow and threshold:
            condition = fragment(text, (m.start(), value.end()))
            condition["measurement"] = measure
            context = fragment(text, (first, m.start()))
            trace.record(
                "condition",
                "需核对阈值、适用对象与结果范围",
                follow.span("p"),
                m.span("attr"),
                follow.span("o"),
                source="定量条件",
                status="pending",
                polarity="否定" if NEGATIVE.search(follow["mod"] or "") else "肯定",
                modality="条件",
                condition=condition,
                qualifiers=[context] if context else [],
            )
        else:
            trace.record(
                "measurement",
                "需核对测量对象与适用范围",
                p,
                m.span("attr") if value["operator"] else None,
                (value.start("value"), value.end()),
                source="定量属性",
                status="pending",
                polarity="肯定",
                modality="测量",
                measurements=[measure],
            )


def _proposal(text, s, p, o, mod, source, **extra):
    proposal = assertion(text, s, p, o, mod)
    proposal[2].update(source=source, **extra)
    return proposal


def _noun_span(head, left, right, mentions):
    """Expand a dependency head through nominal modifiers and nested terms."""
    a, b = head.idx, head.idx + len(head)
    pending = [head]
    while pending:
        for child in pending.pop().children:
            x, y = child.idx, child.idx + len(child)
            if left <= x < y <= right and (
                child.dep_ in NOMINAL_EDGES
                or (
                    child.dep_ == "acl"
                    and child.text in {"体内", "体外", "国内", "国外", "外用", "局部"}
                )
            ):
                a, b = min(a, x), max(b, y)
                pending.append(child)
    for x, y in mentions:
        if left <= x < b and a < y <= right:
            a, b = min(a, x), max(b, y)
    return a, b


def _phrases(text, a, b, head, mentions, *, repair=False):
    a, b = _trim(text, a, b)
    raw = text[a:b]
    if not raw or len(raw) > 48 or not meaningful(raw) or REFERENT.fullmatch(raw):
        return []
    if (a, b) in mentions:
        return [(a, b)]
    if head is not None:
        start, end = _noun_span(head, a, b, mentions)
        if (
            start == a
            and end == b
            and head.pos_ in NOMINAL
            and len(raw) >= 2
            and not COORD.search(raw)
            and not re.search(r"[\d%√×]|^(?:其|该|这些|上述)", raw)
        ):
            return [(a, b)]
    # Character fallback is restricted to simple terms and well-formed
    # coordination. In particular a single standalone letter is never a name.
    if not repair:
        return []
    parts = []
    for join in [*COORD.finditer(text, a, b), None]:
        x, y = _trim(text, a, join.start() if join else b)
        word = text[x:y]
        if (x, y) not in mentions and (
            not NAME_PART.fullmatch(word)
            or not meaningful(word)
            or BAD_PART.search(word)
            or ACTION.search(word)
            or re.search(r"[\d%]|^(?:[A-Za-z]|研究|结果|本品|主要|一种|可以)$", word)
            or len(word) > 10
            or (len(word) == 1 and not COORD.search(raw))
        ):
            return []
        parts.append((x, y))
        if join:
            a = join.end()
    return parts


def _retry(text, lo, hi, tokens, mentions, trace, previous):
    connector = re.match(r"(?:因此|此外|其中|另外)", text[lo:hi])
    if connector:
        lo += connector.end()
    quantifier = QUANTIFIER.match(text, lo, hi)
    if quantifier:
        lo = quantifier.end()
    by_start = {t.idx: t for t in tokens}
    candidates = {m.start(): m.end() for m in ACTION.finditer(text, lo, hi)}
    for t in tokens:
        if (
            t.pos_ == "VERB"
            and t.dep_ not in {"aux:modal", "acl", "amod", "cop"}
            and t.text not in SKIP
        ):
            candidates.setdefault(t.idx, t.idx + len(t))
    for a, b in sorted(candidates.items()):
        token = by_start.get(a)
        children = list(token.children) if token is not None else []
        sh = next((t for t in children if t.dep_ == "nsubj" and lo <= t.idx < a), None)
        if (
            not sh
            and token is not None
            and token.dep_ == "ccomp"
            and token.head.text in {"拟", "计划", "准备"}
        ):
            sh = next(
                (
                    t
                    for t in token.head.children
                    if t.dep_ == "nsubj" and lo <= t.idx < a
                ),
                None,
            )
        oh = next(
            (t for t in children if t.dep_ in {"dobj", "obj"} and b <= t.idx < hi), None
        )
        # 对 X 产生刺激 / 对 X 造成损伤. The prepositional argument
        # precedes the predicate, and the action noun is part of the predicate.
        prep = text.rfind("对", lo, a)
        effect = prep > lo and EFFECT.fullmatch(text, a, hi)
        if effect:
            b = hi
            oh = next(
                (
                    t
                    for t in children
                    if t.dep_ in {"nmod:prep", "obl"} and prep < t.idx < a
                ),
                None,
            )
        if any(x < b and a < y and (x < a or b < y) for x, y in mentions):
            continue
        location = LOCATION.search(text, lo, a) if sh and not effect else None
        if location and not any(
            t.dep_ in {"nmod:prep", "obl"} and location.start() < t.idx < a
            for t in children
        ):
            location = None
        stop = prep if effect else location.start() if location else a
        gap = GAP.search(text[lo:stop])
        end = lo + gap.start()
        mod = gap.group()
        if end > lo and text[end - 1] == "都":
            end -= 1
        left, right = (prep + 1, a) if effect else (b, hi)
        # A conjoined action after a direct object is not a second object.
        # Require a separate nominal head adjacent to the verb. Never copy
        # that object to a following intransitive verb.
        if (
            location
            and oh
            and text[oh.idx - 1 : oh.idx] == "、"
            and (oh.pos_ == "VERB" or secondary_phrases.is_action(oh.text))
        ):
            obj = next(
                (
                    t
                    for t in oh.children
                    if t.pos_ in NOMINAL
                    and t.idx == left
                    and t.idx + len(t) == oh.idx - 1
                ),
                None,
            )
            if not obj:
                continue
            oh, right = obj, oh.idx - 1
        if left >= right:
            continue
        qualifier = ADJUNCT.match(text, left, right)
        if qualifier:
            left = qualifier.end()
        raw = text[a:b]
        # Avoid manufacturing an argument by skipping unparsed words. Only
        # recover a damaged parse with an explicit cue and local noun evidence.
        repair = (
            bool((effect or (location and oh)) and "、" in text[lo:end])
            or bool(ACTION.fullmatch(raw))
            and (
                "、" in text[lo:end]
                or raw.endswith(("至", "到", "于"))
                or REFERENT.fullmatch(text[lo:end]) is not None
                or (sh is not None and oh is not None)
            )
        )
        inherited = False
        if (
            end == lo
            and previous
            and text[lo - 1] in "，,"
            and raw in {"引起", "诱发", "导致", "吸食"}
        ):
            subjects = previous
            inherited = True
            repair = True
        else:
            subjects = _phrases(text, lo, end, sh, mentions, repair=repair)
        if not (effect or repair or (sh is not None and oh is not None)):
            continue
        objects = _phrases(text, left, right, oh, mentions, repair=repair)
        if not subjects and REFERENT.fullmatch(text[lo:end]) and objects:
            for obj in objects:
                trace.record(
                    "reference",
                    "指代对象待核",
                    (a, b),
                    (lo, end),
                    obj,
                    source="依存扩展",
                    status="pending",
                    **intent(mod),
                )
            continue
        if not subjects or not objects or len(subjects) * len(objects) > 32:
            continue
        if (
            not repair
            and not effect
            and (len(raw) < 2 or raw in {"进行", "使用了", "进行过"})
        ):
            continue
        extra = {}
        if qualifier or quantifier or location:
            extra["qualifiers"] = [
                fragment(text, m.span()) for m in (quantifier, qualifier, location) if m
            ]
        if inherited:
            extra["inherited"] = True
        source = (
            "介词宾语"
            if effect
            else (
                "字符边界校正"
                if not sh or not oh or len(token) != b - a
                else "依存扩展"
            )
        )
        for s, o in product(subjects, objects):
            yield _proposal(text, s, (a, b), o, mod, source, **extra)
        return


def recover(doc, local, trace, occupied):
    text = doc.text
    if not re.search(r"[\u3400-\u9fff]", text):
        yield from secondary_phrases.english(doc, occupied)
        return
    mentions = {(m["start"], m["end"]) for m in local}
    tokens = iter(doc)
    current = next(tokens, None)
    for sentence in SENTENCE.finditer(text):
        if is_question(sentence[0]):
            continue
        first, last = sentence.span()
        _events(text, first, last, trace)
        yield from _properties(text, first, last, trace)
        previous = None
        for clause in CLAUSE.finditer(text, first, last):
            lo, hi = _trim(text, *clause.span())
            words = []
            while current is not None and current.idx < hi:
                if current.idx >= lo:
                    words.append(current)
                current = next(tokens, None)
            if not words or PROPERTY.search(clause[0]) or OBSERVATION.search(clause[0]):
                previous = None
                continue
            proposals = list(_retry(text, lo, hi, words, mentions, trace, previous))
            if not proposals and not any(lo <= pos < hi for pos in occupied):
                proposals = list(
                    secondary_phrases.chinese(text, lo, hi, words, mentions, trace)
                )
            previous = None
            if proposals:
                r = proposals[0][2]
                if (
                    r["predicate"]
                    in {
                        "进入至",
                        "进入到",
                        "进入",
                        "迁移至",
                        "附着于",
                        "吸附在",
                        "寄生在",
                    }
                    and not r.get("inherited")
                    and r["polarity"] == "肯定"
                    and r["modality"] == "陈述"
                    and len({o for _, o, _ in proposals}) == 1
                ):
                    previous = list(dict.fromkeys(s for s, _, _ in proposals))
                yield from proposals


def guard(text, relations, trace, local):
    """Do not let another branch silently turn a condition into a fact."""
    kept = []
    spans = {m["id"]: (m["start"], m["end"]) for m in local}
    for r in relations:
        a, b = r["predicate_start"], r["predicate_end"]
        s, o = spans[r["subject_mention"]], spans[r["object_mention"]]
        if re.search(
            r"(?:无|没有|尚无|未有).{0,10}(?:证据|研究|证明|表明|显示)", text[s[0] : a]
        ):
            trace.record(
                "scope", "缺乏证据的描述不能断言", (a, b), s, o, source="范围校验"
            )
            continue
        if REFERENT.fullmatch(text[s[0] : s[1]]):
            if not any(
                c["stage"] == "reference"
                and c["evidence"] == trace.evidence
                and c["predicate_start"] == a
                and c["object"]["start"] == o[0]
                for c in trace.rows
            ):
                trace.record(
                    "reference",
                    "指代对象待核",
                    (a, b),
                    s,
                    o,
                    source="指代校验",
                    status="pending",
                    polarity=r["polarity"],
                    modality=r["modality"],
                )
            continue
        start = max(text.rfind(c, 0, a) for c in "。；;！？!?\n") + 1
        prefix = text[start:a].strip()
        parts = re.split("[，,]", prefix)
        conditional = next((s for s in parts if CONDITIONAL.search(s.strip())), None)
        if not conditional:
            conditional = next(
                (
                    s
                    for s in parts
                    if re.search(r"(?:超过|高于|低于|不少于|大于|小于|[<>≤≥])\s*\d", s)
                ),
                None,
            )
        if conditional:
            if not any(
                c["stage"] == "condition"
                and c["evidence"] == trace.evidence
                and c["predicate_start"] == a
                and c["object"]["start"] == o[0]
                for c in trace.rows
            ):
                position = text.index(conditional, start, a)
                trace.record(
                    "condition",
                    "条件限定的陈述待核",
                    (a, b),
                    s,
                    o,
                    source="条件校验",
                    status="pending",
                    polarity=r["polarity"],
                    modality="条件",
                    condition=fragment(text, (position, position + len(conditional))),
                )
            continue
        kept.append(r)
    return kept
