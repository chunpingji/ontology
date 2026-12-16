"""Choose sentences from a pinned document and build a role-indexed source inventory."""

import re
from collections import defaultdict

from backend.documents import digest
from backend.quantities import AMOUNT
from backend.relations import is_question

GAPS = {"subject_dependency", "object_dependency", "subject_phrase", "object_phrase"}
TITLE = re.compile(
    r"^(?:表\s*\d+[-－]\d+|(?:图|表|附件)\s*\d+\s+|\d+(?:\.\d+)*\s+|[（(]\d+[）)]\s*\S{1,12}$)"
)
BLANK = re.compile(
    r"(?:为|包括|包含|用于(?:防治)?|分别为|目标为|均为)\s*[：:….\s_]*[。]?$"
)
MARKER = re.compile(
    r"并未|没有|未曾|无法|不会|不|未|可以|可能|可|会|拟|计划|主要|易于|容易|通常|多为|往往|有些|很多|均|所有|部分|每年|目前|\b(?:may|can|not|never|could|some|only)\b",
    re.IGNORECASE,
)
MODAL = re.compile(
    r"计划|拟|会|能|可|可以|可能|应该|必须|须|将|没有|未|无法|不|当|如果|若|仅当|而|及|至|\b(?:may|can|could|will|not|must|would|should)\b",
    re.IGNORECASE,
)
BOUNDARY = re.compile(r"(?<=[。！？\n])|(?<=[.!?])(?=\s+[A-Z])")


def overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1]


def pred(c):
    return c["predicate_start"], c["predicate_end"]


def excluded(text):
    s = text.strip()
    if not s or not re.search(r"[A-Za-z\u3400-\u9fff]", s) or is_question(s):
        return "noise"
    if (
        TITLE.match(s)
        or s.endswith(("：", ":", "目录"))
        or re.match(
            r"^(?:联系人|联\s*系\s*人|联系电话|电子邮箱|电话|邮箱|地址)\s*[:：]", s
        )
    ):
        return "heading"
    content = re.sub(r"^(?:因此|综上所述|所以|同时|另外|其中)[，,]", "", s)
    if (
        BLANK.search(content) and not re.search("[，；,;]", content.rstrip("。…."))
    ) or re.fullmatch(
        r"(?:.{0,20}[，,])?(?:.{0,20}均为[，,])+.{0,20}均为。|.{0,12}拟定的[，,]因此。",
        s,
    ):
        return "placeholder"
    return ""


def reasons(text, start, local):
    covered = [r for r in local if r["status"] in ("accepted", "pending")]
    gaps = [
        r
        for r in local
        if r["status"] == "excluded"
        and r["stage"] in GAPS
        and not any(overlaps(pred(r), pred(c)) for c in covered)
    ]
    flags = sorted({r["stage"] for r in gaps})
    for r in covered:
        if r["status"] != "accepted" or not r["object"]:
            continue
        end = r["object"]["end"] - start
        next_item = re.match(
            r"\s*(?:、|和|与|及|\band\b)\s*(?=[\w])", text[end:], re.IGNORECASE
        )
        if next_item and not any(
            pred(c) == pred(r)
            and c["object"]
            and c["object"]["start"] == r["object"]["end"] + next_item.end()
            for c in covered
        ):
            flags.append("incomplete_list")
            break
    if not covered and re.search(
        r"(?:仅当|如果|在.{1,16}条件下|超过.{1,14}[，,]|进而|从而|以致|可能导致|计划|拟(?:研|开)|\b(?:if|unless|may cause|plan to)\b)",
        text,
        re.IGNORECASE,
    ):
        flags.append("scope")
    return flags


def plan(
    graph, units, document, *, selected=(), explore=2, seed="1", all_sentences=False
):
    """Every P code is paragraph-local. Never interpret T/H codes as sentences."""
    meta = graph["documents"][document]
    mentions, prior = defaultdict(list), defaultdict(list)
    for m in graph["mentions"]:
        if m["document"] == document:
            mentions[m["unit"]].append(m)
    for r in graph["relation_candidates"]:
        if "predicate_start" in r and r["evidence"] == f"{document}/{r['unit']}":
            prior[r["unit"]].append(r)
    out, unseen = [], []
    for u in units:
        if not u.code.startswith("P"):
            continue
        start = 0
        for text in BOUNDARY.split(u.text):
            key = f"{u.code}_{start}"
            end = start + len(text)
            local = [
                r
                for r in prior[u.code]
                if start <= r["predicate_start"] < r["predicate_end"] <= end
            ]
            seg = {
                "document": document,
                "corpus_version": meta["corpus_version"],
                "key": key,
                "unit": u.code,
                "offset": start,
                "text": text,
                "prior": local,
                "mentions": [
                    m for m in mentions[u.code] if start <= m["start"] < m["end"] <= end
                ],
                "reasons": [],
                "skip": excluded(text),
            }
            start = end
            if not text.strip():
                continue
            out.append(seg)
            if selected and key not in selected and u.code not in selected:
                seg["skip"] = "out_of_scope"
            elif not seg["skip"]:
                seg["reasons"] = reasons(text, seg["offset"], local)
                if selected or all_sentences:
                    seg["reasons"].append("manual" if selected else "all")
                elif not seg["reasons"]:
                    seg["skip"] = "covered" if local else "no_diagnostic"
                    if not local:
                        unseen.append(seg)
    for seg in sorted(
        unseen, key=lambda s: digest((seed + document + s["key"]).encode())
    )[:explore]:
        seg.update(skip="", reasons=["explore"])
    missing = set(selected) - {s[k] for s in out for k in ("key", "unit")}
    if missing:
        raise ValueError("段落或句子不存在 " + ", ".join(sorted(missing)))
    return out


def inventory(seg):
    """Number by offsets, never by surface. Keep nested arguments and repeated words distinct."""
    from backend.nlp import language, model

    text, offset = seg["text"], seg["offset"]
    spans = defaultdict(set)

    def add(a, b, role):
        if not 0 <= a < b <= len(text):
            return
        a += len(text[a:b]) - len(text[a:b].lstrip())
        b = a + len(text[a:b].rstrip())
        word = text[a:b]
        if not word or len(word) > 80 or not re.search(r"\w", word):
            return
        if role == "p" and (
            MODAL.fullmatch(word)
            or text[b : b + 1] == "的"
            and word in {"严重", "重要", "常见", "主要", "至关重要"}
        ):
            role = "q"
        spans[a, b].add(role)

    for m in seg["mentions"]:
        add(m["start"] - offset, m["end"] - offset, "a")
    for c in seg["prior"]:
        add(c["predicate_start"] - offset, c["predicate_end"] - offset, "p")
        for k in ("subject", "object", "condition"):
            if c.get(k):
                add(
                    c[k]["start"] - offset,
                    c[k]["end"] - offset,
                    "q" if k == "condition" else "a",
                )
        for item in c.get("qualifiers", []):
            add(item["start"] - offset, item["end"] - offset, "q")
    doc = model(language(text), False)(text)
    for token in doc:
        a, b = token.idx, token.idx + len(token)
        if token.pos_ in {"VERB", "AUX"}:
            add(a, b, "p")
            if (
                token.i + 1 < len(doc)
                and doc[token.i + 1].pos_ == "ADP"
                and doc.lang_ == "en"
            ):
                add(a, doc[token.i + 1].idx + len(doc[token.i + 1]), "p")
        elif token.pos_ in {"NOUN", "PROPN", "NUM", "PRON"}:
            add(a, b, "a")
            j = token.i
            while (
                j > 0
                and token.i - j < 5
                and doc[j - 1].pos_ in {"NOUN", "PROPN", "NUM", "ADJ"}
            ):
                j -= 1
            add(doc[j].idx, b, "a")
            if (
                token.left_edge.i < token.i
                and token.i - token.left_edge.i <= 6
                and not re.search(r"[,，。；、]", text[token.left_edge.idx : b])
            ):
                add(token.left_edge.idx, b, "a")
        elif token.pos_ in {"ADV", "DET", "ADJ"}:
            add(a, b, "q")
    for m in AMOUNT.finditer(text):
        add(m.start("value"), m.end(), "a")
        add(*m.span(), "q")
    for m in MARKER.finditer(text):
        add(*m.span(), "q")
    for m in re.finditer(
        r"经(?:由)?[^，。；,]{1,16}?(?:传播|传染|传递)|(?:在|对)[^，。；,]{1,16}?(?=也?会?产生|具有|进行)",
        text,
    ):
        add(*m.span(), "q")
    for m in re.finditer(
        r"(?:仅当|如果|若|当|在)[^，。；,]{1,24}?(?:时|条件下|情况下|范围内|上)(?=[，,]|具有|有)|(?:^|[，,])([^，,。；]{2,28})(?=，(?:会|可|则))|\b(?:if|unless)\b[^,;.]+",
        text,
        re.IGNORECASE,
    ):
        add(*m.span(1 if m[1] else 0), "q" if m[0].endswith(("上", "范围内")) else "c")
    # Allow complete event subjects, scoped subjects and complements beyond the lexicon.
    for m in re.finditer(r"[^，。；、,;!?！？\n]+", text):
        a, b = m.span()
        clause = m[0]
        head = (
            re.match(r"(?:同时|因此|而|另外|目前|并且|其中|综上所述)?", clause).end()
            + a
        )
        if len(clause) <= 18 and (
            b < len(text) and text[b] in "，、" or a and text[a - 1] == "、"
        ):
            add(head, b, "a")
        for x, y in list(spans):
            if not (head <= x < y <= b and "p" in spans[x, y]):
                continue
            if 1 < x - head <= 24:
                left = re.sub(
                    r"(?:没有|无法|未|计划|拟|容易|可能|还会|可|会|主要|也|均|不|仍然)+$",
                    "",
                    text[head:x],
                )
                if left and not re.search("、|；", left):
                    add(head, head + len(left), "a")
            if 1 < b - y <= 24:
                add(y, b, "a")
        for q in re.finditer(r"(.{2,16}?)(?=会|则|才)", clause):
            if re.search(r"不|超过|低于|高于|若|如果", q[0]):
                add(a + q.start(), a + q.end(), "c")
    # Keep high-confidence anchors even when the parser tags a noun as a verb.
    protected = {(m["start"] - offset, m["end"] - offset) for m in seg["mentions"]}
    for m in re.finditer(
        r"(?:^|[，,、])((?:[\u3400-\u9fff]{1,6})的)(?=[\u3400-\u9fff])", text
    ):
        for x, y in list(protected):
            if x == m.end(1):
                add(m.start(1), y, "a")
                protected.add((m.start(1), y))
    predicates = [
        (a, b)
        for (a, b), roles in spans.items()
        if "p" in roles and (a, b) not in protected
    ]
    for (a, b), roles in spans.items():
        if (a, b) in protected:
            continue
        if re.search(
            r"^(?:的|了|如|或|由于|因此|同时)|[\[\]]|[的与或和]$", text[a:b]
        ) or any(
            a <= x < y <= b
            and (a == x or b == y or y - x > 1 and not re.search(r"的|时", text[y:b]))
            for x, y in predicates
        ):
            roles.discard("a")
    return {
        f"t{i}": {
            "start": a + offset,
            "end": b + offset,
            "text": text[a:b],
            "roles": "".join(sorted(spans[a, b])),
        }
        for i, (a, b) in enumerate(sorted(k for k, v in spans.items() if v), 1)
    }
