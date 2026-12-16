"""Discover candidate terms in English or Chinese documents with spaCy, textacy and PyATE."""

import argparse
import json
import re
import sys
import unicodedata
from bisect import bisect_left
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path

import pandas as pd
import spacy
from pyate import TermExtraction, combo_basic, cvalues
from spacy.language import Language
from spacy.matcher import Matcher
from spacy.tokens import Doc
from textacy import extract

from term_structure import DASHES, MODIFIERS, NOMINAL, modifier


ALGORITHMS = {"cvalues": cvalues, "combo_basic": combo_basic}
DEFAULT_ALGORITHM = "cvalues"
MODELS = {"en": "en_core_web_sm", "zh": "zh_core_web_sm"}
LENGTHS = (1, 2, 3, 4, 5, 6)
TITLE_WORD = re.compile(r"(?<![a-zA-Z0-9])[A-Z][a-z]{2,}(?![a-zA-Z0-9])")
IDENTIFIER = re.compile(
    r"[A-Z]{2,}[A-Z0-9]*"
    r"|[A-Za-z]+[0-9][A-Za-z0-9]*"
    r"|[a-z]*[A-Z][a-z]+[A-Z][A-Za-z]*"
)
RRF_K = 60
ASSAY_PREFIX_LABELS = {
    "小鼠": "对象", "大鼠": "对象", "豚鼠": "对象", "仓鼠": "对象",
    "体内": "条件", "体外": "条件",
}
ASSAY_PREFIX = re.compile("|".join(ASSAY_PREFIX_LABELS))
ASSAY_TARGET = re.compile(r"(?P<modifier>[\u3400-\u9fffA-Za-z0-9-]*?)(?:位点|微核|畸变|突变)")
ASSAY_PROJECT = re.compile("试验")


def normalized(text):
    text = " ".join(unicodedata.normalize("NFC", text).split())
    return TITLE_WORD.sub(lambda m: m[0].lower(), text)


def pyate_key(span, offsets=None):
    # PyATE 0.5.5 counts spaces and splits candidate strings to find nested terms.
    words = (token.text for token in span)
    if offsets is not None:
        start, end = offsets
        words = (t.text[max(0, start - t.idx):end - t.idx] for t in span)
    key = " ".join(normalized(word) for word in words)
    return re.sub(r" ([-‐‑–]) ", r"\1", key)


def protected_interiors(doc):
    return {i for a, b, _ in doc._.lexicon_matches or () for i in range(a + 1, b)}


def plausible_phrase(span, lang):
    if len(span) == 1 and IDENTIFIER.fullmatch(span.text):
        return True
    head = span[-1]
    if head.pos_ not in NOMINAL:
        if lang != "zh" or head.pos_ != "VERB" or not any(t.pos_ in NOMINAL for t in span[:-1]):
            return False
        if span.end < len(span.doc) and span.doc[span.end].pos_ in MODIFIERS:
            return False
    for i, token in enumerate(span[:-1]):
        if token.pos_ in MODIFIERS or IDENTIFIER.fullmatch(token.text):
            continue
        if 0 < i < len(span) - 1 and token.text in DASHES:
            continue
        return False
    return True


def complete_compound(span):
    doc = span.doc
    start, end = span.start, span.end

    def joined_dash(i):
        return (doc[i].text in DASHES and not doc[i - 1].whitespace_
                and not doc[i].whitespace_ and doc[i - 1].text[-1].isalnum()
                and doc[i + 1].text[0].isalnum())

    while start >= 2 and joined_dash(start - 1):
        start -= 2
    while end + 1 < len(doc) and joined_dash(end):
        end += 2
    # Chinese segmenters may attach 大 or 小 to the next token and tag 最 as a stop word.
    if (doc.lang_ == "zh" and start > 0 and doc[start - 1].text == "最"
            and not doc[start - 1].whitespace_ and doc[start].text[0] in "大小高低优长短"):
        start -= 1
    return doc[start:end]


def parenthetical_terms(doc, spans):
    """Use the longest candidate before a parenthesized identifier as definition evidence."""
    by_end = {}
    for span in spans:
        if span.end not in by_end or len(span) > len(by_end[span.end]):
            by_end[span.end] = span
    for end, full_form in by_end.items():
        if end + 2 >= len(doc):
            continue
        opening, short, closing = doc[end:end + 3]
        if (opening.text, closing.text) in {("(", ")"), ("（", "）")} and IDENTIFIER.fullmatch(short.text):
            yield full_form
            yield doc[short.i:short.i + 1]


def chinese_noun_phrases(doc):
    """Yield raw character boundaries and PyATE keys from a second Chinese segmentation."""
    from jieba.posseg import cut

    noun_ends = {t.idx + len(t) for t in doc if t.pos_ in NOMINAL}
    for sent in doc.sents:
        cursor = sent.start_char
        phrase_start = phrase_end = cursor
        words = []
        head_length = 0
        # A sentinel flushes the final phrase, including sentences without punctuation.
        for word, tag in chain(cut(sent.text), [("", "")]):
            start = cursor
            cursor += len(word)
            noun = tag.startswith("n") or (tag in {"i", "l"} and cursor in noun_ends)
            modifier = tag in {"a", "an", "b", "z"}
            if tag == "v":
                aligned = doc.char_span(start, cursor)
                # Two agreeing verbal analyses provide a boundary between noun phrases.
                modifier = aligned is None or all(token.pos_ in MODIFIERS for token in aligned)
            if (noun or modifier) and not doc.vocab[word].is_stop:
                if not words:
                    phrase_start = start
                words.append(word)
                if noun:
                    head_length = len(words)
                    phrase_end = cursor
                continue
            if 1 <= head_length <= LENGTHS[-1] and phrase_end - phrase_start >= 2:
                key = " ".join(normalized(part) for part in words[:head_length])
                yield phrase_start, phrase_end, key
            words.clear()
            head_length = 0


for attr in ("domain_terms", "sgrank_ranks", "sgrank_baseline", "term_definitions", "zh_noun_phrases", "assay_mentions"):
    if not Doc.has_extension(attr):
        Doc.set_extension(attr, default=None)


def assay_prefix_boundary(doc, prefix):
    # Accept a fused preposition as in 在体内, but do not read 抗体 / 内化 as 体内.
    token = doc.char_span(prefix.start(), prefix.start() + 1, alignment_mode="expand")[0]
    leading = token.text[:prefix.start() - token.idx]
    return not leading or leading in ASSAY_PREFIX_LABELS or doc.vocab[leading].is_stop


@Language.component("zh_assay_roles")
def zh_assay_roles(doc):
    """Annotate contiguous Chinese assay roles at their exact source characters."""
    if doc.lang_ != "zh" or (len(doc) and not (doc.has_annotation("POS") and doc.has_annotation("SENT_START"))):
        raise ValueError("Place zh_assay_roles after Chinese sentence segmentation and POS tagging.")
    text = doc.text
    mentions = []
    known = set()
    for a, b, _ in doc._.lexicon_matches or ():
        span = doc.char_span(a, b)
        if span is not None:
            known.add((span.start, span.end))
    for sent in doc.sents if len(doc) else ():
        left = sent.start_char
        for project in ASSAY_PROJECT.finditer(text, left, sent.end_char):
            prefixes = [p for p in ASSAY_PREFIX.finditer(text, left, project.start()) if assay_prefix_boundary(doc, p)]
            left = project.end()
            if not prefixes:
                continue
            prefix = prefixes[-1]
            target = ASSAY_TARGET.fullmatch(text, prefix.end(), project.start())
            if target is None:
                continue
            if target.group("modifier"):
                modifiers = doc.char_span(*target.span("modifier"), alignment_mode="expand")
                # A technical compound can be nominal in the parse even when POS says VERB.
                if any(t.pos_ not in MODIFIERS and t.dep_ != "compound:nn"
                       and not ((t.i, t.i + 1) in known and modifier(doc[t.i:t.i + 1], known)) for t in modifiers):
                    continue
            leads = [prefix]
            if (len(prefixes) > 1 and prefixes[-2].end() == prefix.start()
                    and ASSAY_PREFIX_LABELS[prefixes[-2].group()] != ASSAY_PREFIX_LABELS[prefix.group()]):
                leads.insert(0, prefixes[-2])
            parts = [(ASSAY_PREFIX_LABELS[p.group()], p) for p in leads] + [("目标", target), ("项目", project)]
            roles = [{"text": m.group(), "label": label, "start": m.start(), "end": m.end()} for label, m in parts]
            mentions.append({"start": roles[0]["start"], "end": project.end(), "roles": roles})
    doc._.assay_mentions = mentions
    return doc


@Language.factory(
    "domain_terms",
    default_config={"algorithm": DEFAULT_ALGORITHM, "score_document": True, "textacy_topn": 30, "use_jieba": True},
)
def make_domain_terms(nlp, name, algorithm, score_document, textacy_topn, use_jieba):
    if algorithm not in ALGORITHMS or nlp.lang not in MODELS or textacy_topn < 1:
        raise ValueError("Use en or zh, cvalues or combo_basic, and a positive textacy_topn.")
    return DomainTerms(nlp, algorithm, score_document, textacy_topn, use_jieba)


class DomainTerms:
    def __init__(self, nlp, algorithm, score_document, textacy_topn, use_jieba=True):
        self.algorithm = algorithm
        self.score_document = score_document
        self.textacy_topn = textacy_topn
        self.use_jieba = use_jieba and nlp.lang == "zh"
        self.matcher = None
        if nlp.lang == "en":
            self.matcher = Matcher(nlp.vocab)
            self.matcher.add("PYATE", TermExtraction.patterns)

    def __call__(self, doc):
        if len(doc) and not (doc.has_annotation("POS") and doc.has_annotation("SENT_START")):
            raise ValueError("Place domain_terms after sentence segmentation and POS tagging.")
        ranked = extract.keyterms.sgrank(doc, normalize=None, topn=self.textacy_topn)
        ranks = {term: i for i, (term, _) in enumerate(ranked, start=1)}
        spans = {}
        aligned_ranks = {}
        baseline = {}
        interior = protected_interiors(doc)

        def add(span, rank=None):
            span = complete_compound(span)
            if span.start_char in interior or span.end_char in interior:
                return
            spans[(span.start, span.end)] = span
            if rank is not None:
                form = normalized(span.text)
                aligned_ranks[form] = min(rank, aligned_ranks.get(form, rank))

        if self.matcher is not None and len(doc):
            for span in self.matcher(doc, as_spans=True):
                if (len(span) <= LENGTHS[-1] and span[-1].pos_ in NOMINAL
                        and not span[0].is_stop and not span[-1].is_stop
                        and span[0].sent.start == span[-1].sent.start):
                    add(span)
        for sent in doc.sents if len(doc) else ():
            for span in extract.ngrams(sent, n=LENGTHS, filter_punct=False):
                if span.start_char in interior or span.end_char in interior:
                    continue
                raw_key = " ".join(t.text for t in span)
                rank = ranks.get(raw_key)
                if rank is not None:
                    surface = normalized(span.text)
                    baseline[surface] = min(rank, baseline.get(surface, rank))
                if rank is not None or plausible_phrase(span, doc.lang_):
                    add(span, rank)
        phrases = list(chinese_noun_phrases(doc)) if self.use_jieba and len(doc) else []
        if interior:
            phrases = [(a, b, key) for a, b, key in phrases if a not in interior and b not in interior]
        doc._.zh_noun_phrases = phrases
        offsets = chain(((start, end) for start, end, _ in phrases),
                        ((m["start"], m["end"]) for m in doc._.assay_mentions or ()),
                        ((m["start"], m["end"]) for m in doc._.head_mentions or ()),
                        ((a, b) for a, b, _ in doc._.lexicon_matches or ()))
        for start, end in offsets:
            if start in interior or end in interior:
                continue
            span = doc.char_span(start, end)
            if span is not None:
                spans[(span.start, span.end)] = span
        definitions = [s for s in parenthetical_terms(doc, spans.values())
                       if s.start_char not in interior and s.end_char not in interior]
        for span in definitions:
            spans[(span.start, span.end)] = span
        doc.spans["term_candidates"] = [spans[pos] for pos in sorted(spans)]
        doc._.sgrank_ranks = aligned_ranks
        doc._.sgrank_baseline = baseline
        doc._.term_definitions = sorted({normalized(span.text) for span in definitions})
        doc._.domain_terms = rank_corpus([(doc, "")], self.algorithm) if self.score_document else None
        return doc


@dataclass
class Evidence:
    form: str
    example: dict
    segmentations: Counter = field(default_factory=Counter)
    matches: int = 0
    matched_docs: int = 0
    textacy_votes: float = 0.0
    textacy_docs: int = 0
    definition_docs: int = 0
    jieba_docs: int = 0
    in_lexicon: bool = False


def gather_evidence(documents):
    evidence = {}
    corpus_language = None
    for doc, doc_id in documents:
        if corpus_language is not None and doc.lang_ != corpus_language:
            raise ValueError("Rank Chinese and English corpora in separate calls.")
        corpus_language = doc.lang_
        text = doc.text
        mentions = {
            (span.start_char, span.end_char): pyate_key(span) for span in doc.spans["term_candidates"]
        }
        lexicon_offsets = {(a, b) for a, b, _ in doc._.lexicon_matches or ()}
        lexicon_starts = sorted(a for a, _ in lexicon_offsets)
        jieba_terms = set()
        for start, end, key in doc._.zh_noun_phrases or ():
            # Count an overlapping hit at the same exact offsets once. A Jieba boundary
            # inside a spaCy token still has a valid raw mention and a segmented PyATE key.
            i = bisect_left(lexicon_starts, start)
            if i < len(lexicon_starts) and lexicon_starts[i] < end:
                cover = doc.char_span(start, end, alignment_mode="expand")
                key = pyate_key(cover, (start, end))
            mentions[(start, end)] = key
            jieba_terms.add(normalized(text[start:end]))
        roles_by_offset = {(m["start"], m["end"]): m["roles"] for m in doc._.assay_mentions or ()}
        structures = {(m["start"], m["end"]): {"direction": m["direction"], "head": m["head"]}
                      for m in doc._.head_mentions or ()}
        interior = protected_interiors(doc)
        for pos in roles_by_offset.keys() | structures.keys() | lexicon_offsets:
            if pos not in mentions and pos[0] not in interior and pos[1] not in interior:
                # Clip the covering tokens for scoring while keeping the exact raw mention.
                cover = doc.char_span(*pos, alignment_mode="expand")
                mentions[pos] = pyate_key(cover, pos)
        seen = set()
        for (start, end), key in mentions.items():
            surface = text[start:end]
            term = normalized(surface)
            if term not in evidence:
                example = {"doc": doc_id, "start": start, "end": end}
                evidence[term] = Evidence(surface, example)
            item = evidence[term]
            pos = (start, end)
            item.in_lexicon |= pos in lexicon_offsets
            # Keep role and head offsets together with their actual source occurrence.
            if (pos in roles_by_offset, pos in structures) > ("roles" in item.example, "structure" in item.example):
                item.form = surface
                item.example = {"doc": doc_id, "start": start, "end": end}
                if pos in roles_by_offset:
                    item.example["roles"] = roles_by_offset[pos]
                if pos in structures:
                    item.example["structure"] = structures[pos]
            item.segmentations[key] += 1
            item.matches += 1
            seen.add(term)
        for term in seen:
            evidence[term].matched_docs += 1
        for term in jieba_terms:
            evidence[term].jieba_docs += 1
        for term in doc._.term_definitions:
            evidence[term].definition_docs += 1
        for term, rank in doc._.sgrank_ranks.items():
            evidence[term].textacy_votes += 1 / (RRF_K + rank)
            evidence[term].textacy_docs += 1
    return evidence


def reciprocal_ranks(scores):
    positive = pd.Series(scores, dtype=float)
    ranks = positive[positive > 0].rank(ascending=False, method="min")
    return (1 / (RRF_K + ranks)).to_dict()


def rank_corpus(documents, algorithm=DEFAULT_ALGORITHM, known=(), *, exclude_lexicon=True):
    """Rank (processed Doc, document ID) pairs once per corpus. Keep zero-score candidates."""
    scorer = ALGORITHMS[algorithm]
    evidence = gather_evidence(documents)
    if not evidence:
        return []
    counts = Counter()
    keys = {}
    for term, item in evidence.items():
        # Prefer the most frequent segmentation when the same surface form varies in context.
        key = min(item.segmentations, key=lambda k: (-item.segmentations[k], k))
        keys[term] = key
        counts[key] += item.matches
    frequencies = pd.Series(dict(counts), dtype="int64")
    pyate_scores = scorer("", technical_counts=frequencies, have_single_word=True)
    pyate_rr = reciprocal_ranks(pyate_scores)
    textacy_rr = reciprocal_ranks({term: item.textacy_votes for term, item in evidence.items()})
    definition_rr = reciprocal_ranks({term: item.definition_docs for term, item in evidence.items()})
    jieba_rr = reciprocal_ranks({term: item.jieba_docs for term, item in evidence.items() if item.jieba_docs})
    known = {normalized(term) for term in known}
    rows = []
    for term, item in evidence.items():
        if (exclude_lexicon and item.in_lexicon) or term in known:
            continue
        key = keys[term]
        score = (pyate_rr.get(key, 0.0) + textacy_rr.get(term, 0.0)
                 + definition_rr.get(term, 0.0) + jieba_rr.get(term, 0.0))
        rows.append({
            "term": item.form, "score": score,
            "algorithm": algorithm, "pyate_score": float(pyate_scores.get(key, 0.0)),
            "definition_docs": item.definition_docs,
            "jieba_docs": item.jieba_docs,
            "textacy_docs": item.textacy_docs, "matched_docs": item.matched_docs,
            "matches": item.matches, "example": item.example,
        })
    return sorted(rows, key=lambda row: (-row["score"], -row["matched_docs"], -row["matches"], row["term"]))


def read_documents(paths):
    for path in sorted(paths):
        # Preserve CRLF so character offsets refer to the input file's decoded text.
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield stream.read(), str(path)


def add_term_pipeline(nlp, *, lexicons=(), head_patterns=False, assay_roles=False, **config):
    if lexicons:
        paths = [str(Path(path).resolve()) for path in lexicons]
        nlp.add_pipe("term_lexicon", first=True, config={"paths": paths})
    if lexicons or head_patterns:
        nlp.add_pipe("term_structure")
    if assay_roles:
        nlp.add_pipe("zh_assay_roles")
    return nlp.add_pipe("domain_terms", config=config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+", help="UTF-8 text files or directories of .txt files")
    parser.add_argument("--lang", choices=MODELS, required=True)
    parser.add_argument("--algorithm", choices=ALGORITHMS, default=DEFAULT_ALGORITHM)
    parser.add_argument("--no-jieba", action="store_true", help="Disable the second Chinese segmentation")
    parser.add_argument("--assay-roles", action="store_true", help="Compose Chinese assay names from annotated roles")
    parser.add_argument("--lexicon", type=Path, action="append", default=[],
                        help="Protect a domain lexicon and exclude its entries from new terms. Repeat to combine files.")
    parser.add_argument("--head-patterns", action="store_true", help="Enable pre- and post-modifier extraction without a lexicon")
    parser.add_argument("--known", type=Path, help="Existing terms, one per line")
    parser.add_argument("-o", "--output", type=Path, help="Write UTF-8 JSON Lines (default: stdout)")
    args = parser.parse_args()
    if args.assay_roles and args.lang != "zh":
        parser.error("--assay-roles requires --lang zh.")
    files = set()
    for path in args.paths:
        paths = path.rglob("*.txt") if path.is_dir() else (path,)
        files.update(p.resolve() for p in paths)
    resources = {path.resolve() for path in args.lexicon}
    if args.known:
        resources.add(args.known.resolve())
    files.difference_update(resources)
    if not files:
        parser.error("No input documents found.")
    if args.output and args.output.resolve() in files | resources:
        parser.error("Choose an output path separate from the inputs and lexical resources.")
    known = args.known.read_text(encoding="utf-8-sig").splitlines() if args.known else ()
    nlp = spacy.load(MODELS[args.lang])
    add_term_pipeline(nlp, lexicons=args.lexicon, head_patterns=args.head_patterns, assay_roles=args.assay_roles,
                      algorithm=args.algorithm, score_document=False, use_jieba=not args.no_jieba)
    rows = rank_corpus(nlp.pipe(read_documents(files), as_tuples=True), args.algorithm, known)
    output = args.output.open("w", encoding="utf-8") if args.output else nullcontext(sys.stdout)
    with output as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)


if __name__ == "__main__":
    main()
