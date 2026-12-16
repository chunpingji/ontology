"""Local, span-preserving open extraction. No writes to dictionaries or ontologies."""

import re
from itertools import product

from .relations import NEGATIVE, POSSIBLE, is_question, meaningful

VERSION = "3"
# A code can be a document entity even if the tokenizer analyses A as a noun
# or as an article. Require a name stem on both sides, not just two letters.
CODE = r"(?:产品|原料|成分|制剂|设备|药物|部件|材料|样品|项目|product|component|material)\s*(?:[A-Za-z][A-Za-z0-9_-]*|[甲乙丙丁戊己庚辛壬癸])"
PAIR = re.compile(
    rf"(?P<s>{CODE})\s*(?P<context>的(?:活性)?成[分份](?:中)?|中)?"
    rf"(?P<mod>(?:\s|主要|也|还|并不|并未|不|未|并非|可能|计划|拟|无法|会|可|能|已|\b(?:may|might|not|never|does|can|could|will)\b)*)"
    rf"(?P<p>[\u3400-\u9fff]{{1,8}}|[a-zA-Z]{{2,24}})\s*(?P<o>{CODE})",
    re.IGNORECASE,
)
PROCESS = re.compile(
    rf"(?P<s>{CODE})\s*(?P<mod>可能|不|未|拟|计划)?由\s*(?P<o>{CODE})\s*(?:进一步)?(?P<p>加工制得|加工而成|制得|制成)",
    re.IGNORECASE,
)
# Predicate discovery uses verb dependencies, not a vocabulary of allowed verbs.
BOUNDARY = re.compile(r"[，,。；;！？!?\n]")
NOMINAL = {"PROPN", "NOUN"}
SKIP = {
    "是",
    "有",
    "为",
    "及",
    "同时",
    "以及",
    "和",
    "与",
    "或者",
    "还是",
    "等于",
    "and",
    "or",
    "is",
    "are",
}
QUALIFIER = re.compile(
    r"^(?:而|且|但|另外|此外|同时|首先|其次|因此|其中|还有|the |a |an )", re.IGNORECASE
)
LINK = re.compile(r"、|和|及|与|\s+and\s+", re.IGNORECASE)
GAP = re.compile(
    r"(?:主要|还|曾|可能|会|可|能|并不|并非|不|并未|未|拟|计划|也|已经|将|直接|分别|常|均|通常|已|正在|有效|显著|无法|\s|\b(?:may|might|not|never|does|do|can|will|could|did|has|have|should)\b)*$",
    re.IGNORECASE,
)


def intent(modifier):
    modality = (
        "计划"
        if re.search(r"计划|拟|准备", modifier)
        else ("推测" if POSSIBLE.search(modifier) else "陈述")
    )
    return {
        "polarity": "否定" if NEGATIVE.search(modifier) else "肯定",
        "modality": modality,
    }


def assertion(text, s, p, o, modifier):
    """All three arguments are source offsets; labels never replace a quotation."""
    a, b = p
    return (
        s,
        o,
        {
            "predicate": text[a:b],
            "predicate_start": a,
            "predicate_end": b,
            **intent(modifier),
        },
    )


def _trim(text, a, b):
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def _arguments(text, a, b, spans, tokens):
    """Accept whole noun phrases only. Never skip words to find a nearby entity."""
    a, b = _trim(text, a, b)
    if a >= b:
        return []
    result = []
    for link in [*LINK.finditer(text, a, b), None]:
        x, y = _trim(text, a, link.start() if link else b)
        prefix = QUALIFIER.match(text[x:y])
        if prefix and (x, y) not in spans:
            x += prefix.end()
        raw = text[x:y]
        if (
            not meaningful(raw)
            or len(raw) > 48
            or raw
            in {"病原", "主要病原", "本品", "本次", "本研究", "结果", "研究", "其中"}
        ):
            return []
        if (x, y) not in spans:
            words = [t for t in tokens if x <= t.idx < y]
            if not words or words[0].idx != x or words[-1].idx + len(words[-1]) != y:
                return []
            if words[-1].pos_ not in NOMINAL or any(
                t.pos_ not in NOMINAL | {"ADJ"} for t in words
            ):
                return []
            if len(raw) < 2 or len(words) > 5 or re.search(r"[的了着]|[\d%√×]", raw):
                return []
        result.append((x, y))
        if link:
            a = link.end()
    return result


def _clauses(sent):
    current = []
    for t in sent:
        if BOUNDARY.search(t.text) or (t.is_punct and t.text == "."):
            if current:
                yield current
            current = []
        elif not t.is_space:
            current.append(t)
    if current:
        yield current


def _code_predicate(match, tokens, known):
    """Codes can confuse POS tagging. Don't accept arbitrary text between codes."""
    p = match["p"].casefold()
    if p in SKIP or re.search(r"[的或与及和被]|相比|之间|而非|是否|能否", p):
        return False
    if p in known or p in {
        "含",
        "包含",
        "包括",
        "含有",
        "混合",
        "替代",
        "混配",
        "优于",
    }:
        return True
    return any(
        t.pos_ == "VERB"
        and t.idx == match.start("p")
        and t.idx + len(t) == match.end("p")
        for t in tokens
    )


def extract(doc, local, known=(), *, trace=None):
    """Use explicit SVO dependencies and a limited set of local phrase shapes."""
    text = doc.text
    spans = {(m["start"], m["end"]) for m in local}
    for sent in doc.sents:
        if is_question(sent.text):
            continue
        inherited = []
        for tokens in _clauses(sent):
            lo, hi = tokens[0].idx, tokens[-1].idx + len(tokens[-1])
            if text[hi - 1] == ".":
                hi -= 1
            clause = text[lo:hi]
            prev, inherited = inherited, []
            process = PROCESS.fullmatch(text, lo, hi)
            match = process or PAIR.fullmatch(text, lo, hi)
            if match:
                if process or _code_predicate(match, tokens, known):
                    yield assertion(
                        text,
                        match.span("s"),
                        match.span("p"),
                        match.span("o"),
                        match["mod"] or "",
                    )
                elif trace:
                    trace.record(
                        "predicate",
                        "代号之间缺乏谓词证据",
                        match.span("p"),
                        match.span("s"),
                        match.span("o"),
                        source="代号",
                    )
                continue

            # Keep the topic only for an explicit "X ...，主要病原包括 ..." list.
            topic = re.match(r"(?:主要)?病原(?:体)?(?:包括|有|为)", clause)
            if topic:
                start = sent.start_char
                subject = next(
                    (
                        m
                        for m in local
                        if m["start"] == start
                        and m["end"] < lo
                        and text[m["end"] : lo].startswith("是")
                    ),
                    None,
                )
                if subject and text[start:lo].count("，") == 1:
                    stop = hi - int(text[hi - 1] == "等")
                    for ob in _arguments(text, lo + topic.end(), stop, spans, tokens):
                        yield assertion(
                            text,
                            (start, subject["end"]),
                            (lo, lo + topic.end()),
                            ob,
                            "",
                        )
                continue

            for i, t in enumerate(tokens):
                a, b = t.idx, t.idx + len(t)
                locative = (
                    i + 1 < len(tokens)
                    and tokens[i + 1].text in ("在", "于")
                    and tokens[i + 1].pos_ == "ADP"
                )
                if t.text.casefold() in SKIP or t.dep_ in {
                    "aux:modal",
                    "cop",
                    "acl",
                    "amod",
                }:
                    continue
                if locative:
                    b = tokens[i + 1].idx + len(tokens[i + 1])
                guided = text[a:b].casefold() in known
                if (
                    not guided
                    and t.pos_ != "VERB"
                    and not (locative and t.pos_ == "NOUN")
                ):
                    continue
                # A predicate inside a longer term (e.g. 促进剂) is not an assertion.
                if any(x < b and a < y for x, y in spans):
                    if trace:
                        trace.record("overlap", "谓词与已有提及重叠", (a, b))
                    continue
                modifier = GAP.search(text[lo:a])
                end = lo + modifier.start()
                subjects = _arguments(text, lo, end, spans, tokens)
                explicit = any(
                    c.dep_ == "nsubj" and lo <= c.idx < a for c in t.children
                )
                # Permit an omitted subject only for one immediately adjacent,
                # coordinated action following a positive locative clause.
                if not subjects and prev and end == lo and i == 0:
                    subjects = prev
                elif not subjects or not (explicit or guided):
                    if trace:
                        if not subjects:
                            reason = (
                                "分句内缺少主语"
                                if end == lo
                                else "主语短语边界或词性不符合要求"
                            )
                            trace.record(
                                "subject_phrase",
                                reason,
                                (a, b),
                                attempted_subject=text[lo:end],
                            )
                        else:
                            trace.record(
                                "subject_dependency",
                                "缺少直接主语依存关系",
                                (a, b),
                                subjects[0],
                            )
                    continue
                if (
                    not locative
                    and not guided
                    and not any(
                        c.dep_ in {"dobj", "obj"} and b <= c.idx < hi
                        for c in t.children
                    )
                ):
                    if trace:
                        trace.record(
                            "object_dependency", "缺少宾语依存关系", (a, b), subjects[0]
                        )
                    continue
                stop = hi - int(text[hi - 1] == "等")
                objects = _arguments(text, b, stop, spans, tokens)
                if not objects or len(subjects) * len(objects) > 32:
                    if trace:
                        trace.record(
                            "object_phrase",
                            "宾语短语校验失败" if not objects else "并列组合过多",
                            (a, b),
                            subjects[0],
                            attempted_object=text[b:stop],
                        )
                    continue
                for s, o in product(subjects, objects):
                    candidate = assertion(text, s, (a, b), o, modifier.group())
                    if trace and s[0] < lo:
                        candidate[2]["inherited"] = True
                    yield candidate
                if (
                    locative
                    and not NEGATIVE.search(modifier.group())
                    and not POSSIBLE.search(modifier.group())
                    and (not trace or not re.search(r"计划|拟|准备", modifier.group()))
                ):
                    inherited = subjects
                break


def literal_pattern(ontology):
    """Literal, longest-first phrase matching with Latin word boundaries."""
    expressions = {
        s for p in ontology.get("predicates", []) for s in p["expressions"] if s
    }
    parts = []
    for value in sorted(expressions, key=lambda x: (-len(x), x)):
        left = r"(?<![a-z0-9_])" if value[0].isascii() and value[0].isalnum() else ""
        right = r"(?![a-z0-9_])" if value[-1].isascii() and value[-1].isalnum() else ""
        parts.append(left + r"\s+".join(re.escape(t) for t in value.split()) + right)
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


def _guided_argument(text, a, b, spans, tokens):
    a, b = _trim(text, a, b)
    if re.fullmatch(CODE, text[a:b], re.IGNORECASE) or (a, b) in spans:
        return [(a, b)]
    return _arguments(text, a, b, spans, tokens)


def guided_expressions(doc, local, pattern):
    """A type match alone never creates an assertion. Both arguments must touch
    the phrase or its modifiers in the same clause, with source offsets."""
    text = doc.text
    spans = {(m["start"], m["end"]) for m in local}
    for sent in doc.sents:
        if is_question(sent.text):
            continue
        for tokens in _clauses(sent):
            lo, hi = tokens[0].idx, tokens[-1].idx + len(tokens[-1])
            if text[hi - 1] == ".":
                hi -= 1
            for match in pattern.finditer(text, lo, hi):
                a, b = match.span()
                if any(x < b and a < y and (x < a or y > b) for x, y in spans):
                    continue
                modifier = GAP.search(text[lo:a])
                end = lo + modifier.start()
                if end <= lo or b >= hi:
                    continue
                context = re.search(r"的(?:活性)?成[分份](?:中)?$", text[lo:end])
                if context:
                    end = lo + context.start()
                subjects = _guided_argument(text, lo, end, spans, tokens)
                if not subjects:
                    continue
                stop = hi - int(text[hi - 1] == "等")
                objects = _guided_argument(text, b, stop, spans, tokens)
                if not objects or len(subjects) * len(objects) > 32:
                    continue
                for s, o in product(subjects, objects):
                    yield assertion(text, s, (a, b), o, modifier.group())


def add(
    doc,
    local,
    nodes,
    relations,
    eid,
    document,
    unit,
    guided,
    known,
    *,
    pattern=None,
    trace=None,
    contextual=False,
):
    """Create missing span nodes only when they support an accepted assertion."""
    candidates = (
        guided_expressions(doc, local, pattern)
        if pattern
        else extract(doc, local, known, trace=trace)
    )
    proposals = list(candidates)
    if trace and not pattern:
        from .open_recovery import PROPERTY, recover

        # A mistagged designator inside a coded declaration (e.g. 产品甲)
        # cannot stand in for the attribute predicate.
        protected = [m.span("s") for m in PROPERTY.finditer(doc.text)]
        for _, _, r in proposals:
            if any(x <= r["predicate_start"] < y for x, y in protected):
                trace.record(
                    "overlap",
                    "谓词位于属性主体内部",
                    (r["predicate_start"], r["predicate_end"]),
                )
        proposals = [
            p
            for p in proposals
            if not any(x <= p[2]["predicate_start"] < y for x, y in protected)
        ]
        occupied = {r["predicate_start"] for r in guided}
        occupied.update(r["predicate_start"] for _, _, r in proposals)
        proposals.extend(recover(doc, local, trace, occupied))
        if contextual:
            from .document_relations import supplement

            proposals = supplement(doc.text, trace, proposals, guided)
    append_proposals(
        doc.text,
        local,
        nodes,
        relations,
        eid,
        document,
        unit,
        guided,
        proposals,
        trace,
        guided_mode=bool(pattern),
    )


def append_proposals(
    text,
    local,
    nodes,
    relations,
    eid,
    document,
    unit,
    guided,
    proposals,
    trace,
    *,
    guided_mode=False,
):
    by_span = {(m["start"], m["end"]): m for m in local}

    def mention(span):
        if span in by_span:
            return by_span[span]
        a, b = span
        mid = f"{eid}/{a}-{b}"
        return {
            "id": mid,
            "node": mid,
            "concept": None,
            "choices": [],
            "document": document,
            "unit": unit,
            "start": a,
            "end": b,
            "text": text[a:b],
        }

    previous = list(guided)
    for left, right, r in proposals:
        s, o = mention(left), mention(right)
        source = r.pop("source", "本体引导" if guided_mode else "开放抽取")
        if s["node"] == o["node"] or s["text"] == o["text"]:
            if trace:
                trace.record(
                    "same",
                    "主宾相同",
                    (r["predicate_start"], r["predicate_end"]),
                    left,
                    right,
                    source=source,
                )
            continue
        duplicate = next(
            (
                item
                for item in previous
                if s["id"] == item["subject_mention"]
                and o["id"] == item["object_mention"]
                and item["predicate_start"] < r["predicate_end"]
                and r["predicate_start"] < item["predicate_end"]
            ),
            None,
        )
        if duplicate:
            if trace:
                sources = duplicate.setdefault("sources", ["规则"])
                if source not in sources:
                    sources.append(source)
                for key in ("qualifiers", "inherited", "condition", "measurements"):
                    if key in r:
                        duplicate.setdefault(key, r[key])
            continue
        if trace:
            r["sources"] = [source]
        for m in (s, o):
            if m["node"] not in nodes:
                local.append(m)
                by_span[m["start"], m["end"]] = m
                nodes[m["node"]] = {
                    "id": m["node"],
                    "name": m["text"],
                    "type": "未链接",
                    "type_id": None,
                    "concept": None,
                }
        relations.append(
            dict(
                r,
                subject=s["node"],
                object=o["node"],
                subject_mention=s["id"],
                object_mention=o["id"],
                evidence=eid,
                extraction_method="ontology" if guided_mode else "open_ie",
            )
        )
        if trace:
            previous.append(relations[-1])
    local.sort(key=lambda m: (m["start"], -m["end"]))


def map_predicate(r, nodes, ontology, *, diagnostics=None):
    """Never infer a fact from types or replace the raw source expression."""
    r.update(ontology_predicate=None, ontology_version=None, mapping_status="unmapped")
    if not ontology:
        return

    def normalized(value):
        return " ".join(value.casefold().split())

    candidates = [
        p
        for p in ontology["predicates"]
        if any(
            normalized(r["raw_predicate"]) == normalized(x) for x in p["expressions"]
        )
    ]
    if not candidates:
        if diagnostics is not None:
            diagnostics.append("未命中已启用谓词的表达")
        return
    valid = []
    unresolved = False
    ancestors = ontology.get("ancestors", {})

    def class_id(node):
        binding = node.get("ontology_binding") or node.get("class_binding", {})
        if binding.get("needs_review"):
            return None
        value = binding.get("class_id") or node.get("type_id")
        return value if "ancestors" not in ontology or value in ancestors else None

    for p in candidates:
        if p.get("inactive_type"):
            if diagnostics is not None:
                diagnostics.append(p["name"] + " · 约束类未生效")
            unresolved = True
            continue
        checks = [
            (side, class_id(nodes[r[side]]), p[side + "_type"])
            for side in ("subject", "object")
            if p.get(side + "_type")
        ]
        conflict = False
        missing = False
        for side, actual, expected in checks:
            if not actual:
                missing = True
            elif actual == expected or expected in ancestors.get(actual, ()):
                continue
            else:
                conflict = True
            if diagnostics is not None:
                labels = ontology.get("class_names", {})
                role = "主语" if side == "subject" else "宾语"
                detail = (
                    "缺少生效类型"
                    if not actual
                    else "类型不符（" + labels.get(actual, actual) + "）"
                )
                diagnostics.append(
                    f"{p['name']} · {role}{detail}，要求 {labels.get(expected, expected)}"
                )
        if conflict:
            continue
        if missing:
            unresolved = True
        else:
            valid.append(p)
    if len(valid) != 1 or unresolved:
        if diagnostics is not None and len(valid) > 1:
            diagnostics.append(
                "同时符合约束的谓词有 " + "、".join(v["name"] for v in valid)
            )
        r.update(
            mapping_status="needs_review",
            mapping_reason="多个匹配谓词"
            if len(valid) > 1
            else "实体类型缺失或不符合约束",
        )
        return
    target = valid[0]
    for lang in ("zh", "en"):
        if any(
            normalized(s) == normalized(r["raw_predicate"])
            for s in target.get(lang, [])
        ):
            r["mapping_language"] = lang
            break
    r.update(
        mapping_status="mapped",
        ontology_predicate=target["id"],
        ontology_predicate_name=target["name"],
        ontology_version=ontology["version"],
    )
