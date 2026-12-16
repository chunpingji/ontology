"""Protect known terminology before tagging and propose nominal compounds in both languages."""

import gzip
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

from spacy.language import Language
from spacy.tokens import Doc


# Han characters can begin a term inside an unsegmented string. Latin words remain whole.
HAN = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]"
LEXICAL_UNIT = re.compile(rf"{HAN}|(?:(?!{HAN})[^\W_])+|[\r\n]|[^\s]")
NOMINAL = {"NOUN", "PROPN"}
MODIFIERS = NOMINAL | {"ADJ", "NUM"}
DASHES = {"-", "‐", "‑", "–"}
PREPOSITIONS = {"of", "for", "in", "to", "under", "with", "by", "at"}
PARENS = re.compile(r"[ \t]*(?:（([^（）()\r\n]+)）|\(([^（）()\r\n]+)\))")

for attribute in ("lexicon_matches", "head_mentions"):
    if not Doc.has_extension(attribute):
        Doc.set_extension(attribute, default=None)


def lexicon_entries(path):
    path = Path(path)
    if path.suffix.lower() in {".xml", ".gz"}:
        opener = gzip.open if path.suffix.lower() == ".gz" else open
        with opener(path, "rb") as stream:
            events = ElementTree.iterparse(stream, events=("start", "end"))
            _, root = next(events)
            if root.tag != "DescriptorRecordSet":
                raise ValueError(f"{path}: expected NLM MeSH descriptor XML (DescriptorRecordSet).")
            for event, record in events:
                if event == "end" and record.tag == "DescriptorRecord":
                    for node in record.findall("DescriptorName/String") + record.findall("ConceptList/Concept/TermList/Term/String"):
                        if node.text:
                            yield " ".join(node.text.split()), ""
                    root.clear()
        return
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            columns = line.split("\t")
            if len(columns) > 2 or (len(columns) == 2 and columns[1] != "NOUN" and not columns[1].isdigit()):
                raise ValueError(f"{path}:{number}: expected a term optionally followed by a tab and NOUN or a frequency.")
            yield columns[0].strip(), "NOUN" if columns[-1] == "NOUN" and len(columns) == 2 else ""


@Language.factory("term_lexicon", default_config={"paths": []})
def make_term_lexicon(nlp, name, paths):
    return TermLexicon(paths)


class TermLexicon:
    def __init__(self, paths):
        self.folded = {}
        self.exact = {}
        self.extend(entry for path in paths for entry in lexicon_entries(path))

    def extend(self, entries):
        """Load a pinned, in-memory dictionary before running any documents."""
        widths = defaultdict(set)
        for term, pos in entries:
            parts = tuple(LEXICAL_UNIT.findall(term))
            if not parts:
                continue
            folded = tuple(p.casefold() for p in parts)
            # Short forms such as AUC are case-sensitive. Headings match ordinary words.
            exact = len(parts) == 1 and term.isascii() and (term.isupper() or re.search(r"[a-z][A-Z]", term))
            lookup, key = (self.exact, parts) if exact else (self.folded, folded)
            lookup[key] = pos or lookup.get(key, "")
        for parts in (*self.folded, *self.exact):
            widths[parts[0].casefold()].add(len(parts))
        self.widths = {first: sorted(sizes, reverse=True) for first, sizes in widths.items()}

    def matches(self, text):
        tokens = list(LEXICAL_UNIT.finditer(text))
        raw = tuple(t.group() for t in tokens)
        folded = tuple(t.casefold() for t in raw)
        i = 0
        while i < len(tokens):
            for width in self.widths.get(folded[i], ()):
                end = i + width
                if end > len(tokens):
                    continue
                pos = self.exact.get(raw[i:end])
                if pos is None:
                    pos = self.folded.get(folded[i:end])
                if pos is not None:
                    yield tokens[i].start(), tokens[end - 1].end(), pos
                    i = end
                    break
            else:
                i += 1

    def contains(self, text):
        text = text.strip()
        return any(a == 0 and b == len(text) for a, b, _ in self.matches(text))

    def __call__(self, doc):
        matches = list(self.matches(doc.text))
        doc._.lexicon_matches = matches
        if matches and doc.lang_ == "zh":
            if doc.has_annotation("DEP"):
                raise ValueError("Add term_lexicon first, before the Chinese tagger and parser.")
            edges = sorted({p for start, end, _ in matches for p in (start, end)})
            with doc.retokenize() as retokenizer:
                for token in doc:
                    left, right = token.idx, token.idx + len(token)
                    inside = edges[bisect_right(edges, left):bisect_left(edges, right)]
                    if inside:
                        bounds = [0] + [p - left for p in inside] + [len(token)]
                        pieces = [token.text[a:b] for a, b in zip(bounds, bounds[1:])]
                        # Each new token starts unattached. A pre-set arc constrains the later parser.
                        retokenizer.split(token, pieces, heads=[(token, j) for j in range(len(pieces))])
            with doc.retokenize() as retokenizer:
                for start, end, _ in matches:
                    span = doc.char_span(start, end)
                    if span is not None and len(span) > 1:
                        retokenizer.merge(span)
        return doc


def modifier(span, known):
    token = span.root
    if token.is_stop or token.is_space or token.text == "相关":
        return False
    if (span.start, span.end) in known:
        # A matched domain term can be mistagged as a verb in a nominal relation.
        if len(span) > 1 or token.dep_ in {"nmod:prep", "amod", "dobj", "compound", "pobj"}:
            return True
    return token.pos_ in MODIFIERS or token.dep_ == "compound:nn"


def left_starts(units, head, known, lang):
    """Keep the longest modifier and alternative starts at protected terms."""
    starts = []
    j = head - 1
    while j >= 0:
        unit = units[j]
        if modifier(unit, known):
            if (unit.start, unit.end) in known:
                starts.append(unit.start_char)
        elif (j > 0 and (unit.text in DASHES or (lang == "zh" and unit.text == "的"))
              and modifier(units[j - 1], known)):
            pass
        else:
            break
        j -= 1
    if j + 1 < head:
        starts.append(units[j + 1].start_char)
    return sorted(set(starts))


def postmodifier_end(doc, units, i, known, sentence_end):
    head = units[i]
    if i + 1 >= len(units):
        return None
    following = units[i + 1]
    if following.text.startswith(("（", "(")):
        match = PARENS.match(doc.text, head.end_char, sentence_end)
        if match:
            inside = match.span(1 if match.group(1) is not None else 2)
            content = doc.char_span(*inside, alignment_mode="expand")
            if content is not None and all(modifier(doc[t.i:t.i + 1], known) for t in content):
                return match.end()
    if doc.lang_ != "en" or following.text.lower() not in PREPOSITIONS:
        return None
    prep = following.root
    if prep.dep_ != "prep" or not head.start <= prep.head.i < head.end:
        return None
    obj = next((child for child in prep.children if child.dep_ == "pobj" and child.pos_ in NOMINAL), None)
    if obj is None:
        return None
    for j in range(i + 2, len(units)):
        unit = units[j]
        if j == i + 2 and unit.text.lower() in {"the", "a", "an"}:
            continue
        if not (modifier(unit, known) or unit.text in DASHES):
            break
        if unit.start <= obj.i < unit.end:
            return unit.end_char
    return None


@Language.component("term_structure")
def term_structure(doc):
    if len(doc) and not (doc.has_annotation("POS") and doc.has_annotation("SENT_START")):
        raise ValueError("Place term_structure after sentence segmentation and POS tagging.")
    protected = {}
    for start, end, pos in doc._.lexicon_matches or ():
        span = doc.char_span(start, end)
        if span is None or span[0].sent.start != span[-1].sent.start:
            continue
        protected[span.start] = span
        if pos and len(span) == 1:
            span[0].pos_ = pos
            if doc.lang_ == "zh":
                span[0].tag_ = "NN"
    known = {(span.start, span.end) for span in protected.values()}
    mentions = {}
    for sent in doc.sents if len(doc) else ():
        units = []
        k = sent.start
        while k < sent.end:
            span = protected.get(k) or doc[k:k + 1]
            units.append(span)
            k = span.end
        for i, head in enumerate(units):
            if head.root.is_stop or (head.root.pos_ not in NOMINAL and head.text != "试验" and (head.start, head.end) not in known):
                continue
            starts = left_starts(units, i, known, doc.lang_)
            head_info = {"text": head.text, "start": head.start_char, "end": head.end_char}
            for start in starts:
                mentions.setdefault((start, head.end_char), {"direction": "pre", "head": head_info})
            end = postmodifier_end(doc, units, i, known, sent.end_char)
            if end is not None:
                mentions[(head.start_char, end)] = {"direction": "post", "head": head_info}
                for start in starts:
                    mentions[(start, end)] = {"direction": "both", "head": head_info}
    doc._.head_mentions = [{"start": a, "end": b, **analysis} for (a, b), analysis in mentions.items()]
    return doc
