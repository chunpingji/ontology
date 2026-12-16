"""Independent boundary checks for unresolved clauses."""

import re

from .open_relations import GAP, SKIP, _clauses, assertion, intent
from .relation_candidates import fragment
from .relations import is_question

ARTICLE = re.compile(r"(?:a|an|the)\s+", re.IGNORECASE)
ATTRIBUTIVE = {"compound", "amod", "det", "poss", "nmod", "punct"}
NOUN = {"NOUN", "PROPN"}
MODIFIERS = {"ADJ", "NOUN", "PROPN", "DET"}


def _english_np(text, tokens, head):
    if not tokens or head not in tokens or head.pos_ not in NOUN or len(tokens) > 10:
        return None
    lo = tokens[0].idx
    hi = tokens[-1].idx + len(tokens[-1])
    for i, t in enumerate(tokens):
        if t == head:
            continue
        if (
            t.text in {"-", "–", "‑"}
            and i
            and i + 1 < len(tokens)
            and tokens[i - 1].idx + len(tokens[i - 1]) == t.idx
            and t.idx + len(t) == tokens[i + 1].idx
        ):
            continue
        if (
            t.dep_ not in ATTRIBUTIVE
            or t.pos_ not in MODIFIERS
            or not lo <= t.head.idx < hi
            or (t.pos_ == "DET" and not ARTICLE.match(text, t.idx))
        ):
            return None
    if article := ARTICLE.match(text, lo, hi):
        lo = article.end()
    return (lo, hi) if 1 < hi - lo <= 64 else None


def english(doc, occupied):
    """Handle hyphenated terms and preserve a trailing purpose as a qualifier."""
    text = doc.text
    for sent in doc.sents:
        if is_question(sent.text):
            continue
        for words in _clauses(sent):
            for i, verb in enumerate(words):
                if (
                    verb.dep_ != "ROOT"
                    or verb.pos_ != "VERB"
                    or verb.idx in occupied
                    or verb.text.lower() in SKIP
                ):
                    continue
                sh = next((c for c in verb.children if c.dep_ == "nsubj"), None)
                oh = next((c for c in verb.children if c.dep_ in {"obj", "dobj"}), None)
                if not sh or not oh:
                    continue
                j = i
                while j and words[j - 1].dep_ in {"aux", "neg"}:
                    j -= 1
                s = _english_np(text, words[:j], sh)
                end = next(
                    (
                        k
                        for k, t in enumerate(words)
                        if t.idx > oh.idx
                        and (
                            t.dep_ == "prep"
                            or t.text.lower() == "to"
                            and t.head.dep_ == "advcl"
                        )
                    ),
                    len(words),
                )
                o = _english_np(text, words[i + 1 : end], oh)
                if not s or not o:
                    continue
                proposal = assertion(
                    text, s, (verb.idx, verb.idx + len(verb)), o, text[s[1] : verb.idx]
                )
                proposal[2]["source"] = "依存扩展"
                if end < len(words):
                    proposal[2]["qualifiers"] = [
                        fragment(text, (words[end].idx, words[-1].idx + len(words[-1])))
                    ]
                yield proposal


SIMPLE = re.compile(r"[A-Za-z\u3400-\u9fff]{2,20}")
EXCLUDE = re.compile(
    r"^(?:如|当|该|其|这|本品|有|无|未|不|在|对|从|由|通过|由于|为|研究|结果|目录|参考|包括|用于|急需|需要|应当|必须)"
    r"|(?:进行|表明|观察|证实|是否|无法|本研究|情况|现状|问题|方面|目标|依据|计划|背景|建议|要求)$"
)
NOUN_END = {"l", "j", "eng", "g", "zg"}
FREQUENCY = re.compile("定期|持续|经常|反复|逐步|每天|每年")


def _nominal(parts, raw):
    # A single internal action word can be a modifier of a compound term.
    # A bare action or multiple competing predicates do not identify a name.
    if not parts or not SIMPLE.fullmatch(raw) or EXCLUDE.search(raw):
        return False
    if not (parts[-1][1].startswith("n") or parts[-1][1] in NOUN_END):
        return False
    return (
        len(parts) <= 6
        and sum(tag.startswith("v") for _, tag in parts) <= 1
        and all(
            tag.startswith(("n", "v")) or tag in NOUN_END | {"a", "an", "b", "z", "s"}
            for _, tag in parts
        )
    )


def is_action(text):
    from jieba.posseg import cut

    return any(word == text and tag == "v" for word, tag in cut(text))


def chinese(text, lo, hi, tokens, mentions, trace):
    """Ask a second segmenter only about short, unresolved nominal clauses."""
    if not 6 <= hi - lo <= 54 or not re.fullmatch(
        r"[A-Za-z\u3400-\u9fff]+", text[lo:hi]
    ):
        return
    from jieba.posseg import cut

    parts = [(w, tag) for w, tag in cut(text[lo:hi])]
    cursor = lo
    proposals = []
    for i, (word, tag) in enumerate(parts):
        a = cursor
        cursor += len(word)
        if (
            not i
            or i == len(parts) - 1
            or tag not in {"v", "vn"}
            or not 2 <= len(word) <= 5
            or word in SKIP
            or word
            in {
                "进行",
                "通过",
                "出现",
                "需要",
                "可以",
                "计划",
                "分析",
                "研究",
                "相关",
                "存在",
                "选择",
                "作为",
                "采用",
                "设计",
                "开发的",
            }
            or any(x < cursor and a < y and (x < a or cursor < y) for x, y in mentions)
        ):
            continue
        gap = GAP.search(text[lo:a])
        end = lo + gap.start()
        freq = next(
            (m for m in FREQUENCY.finditer(text, lo, end) if m.end() == end), None
        )
        if freq:
            end = freq.start()
        prefix = parts[:i]
        while prefix and sum(len(w) for w, _ in prefix) > end - lo:
            prefix = prefix[:-1]
        if sum(len(w) for w, _ in prefix) != end - lo:
            continue
        if not _nominal(prefix, text[lo:end]) or not _nominal(
            parts[i + 1 :], text[cursor:hi]
        ):
            continue
        aligned = any(
            t.idx == a and len(t) == len(word) and t.pos_ == "VERB" for t in tokens
        )
        proposal = assertion(text, (lo, end), (a, cursor), (cursor, hi), gap.group())
        proposal[2]["source"] = "双分词校验"
        if freq:
            proposal[2]["qualifiers"] = [fragment(text, freq.span())]
        # Require corroboration before admission. A single verbal reading
        # remains useful for review, especially when the other parse is nominal.
        corroborated = aligned or (
            tag == "v"
            and bool(gap.group())
            and intent(gap.group())["modality"] == "计划"
        )
        proposals.append((proposal, corroborated))
    for (s, o, r), verified in proposals:
        if verified and len(proposals) == 1:
            yield s, o, r
        else:
            trace.record(
                "segmentation",
                "分词或词性分析不一致",
                (r["predicate_start"], r["predicate_end"]),
                s,
                o,
                status="pending",
                source=r["source"],
                polarity=r["polarity"],
                modality=r["modality"],
                qualifiers=r.get("qualifiers", []),
            )
