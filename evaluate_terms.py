"""Compare textacy SGRank and both PyATE configurations on a labeled corpus."""

import argparse
import json
from collections import Counter
from pathlib import Path

import spacy

from term_pipeline import ALGORITHMS, MODELS, RRF_K, add_term_pipeline, normalized, rank_corpus


def metrics(ranking, gold, k):
    selected = set(ranking[:k])
    hits = len(selected & gold)
    return {
        "candidates": len(ranking),
        "candidate_recall": len(set(ranking) & gold) / len(gold),
        "hits_at_k": hits,
        "precision_at_k": hits / k,
        "recall_at_k": hits / len(gold),
    }


def evaluate(records, lang, k, known=(), *, use_jieba=True, lexicons=(), head_patterns=False):
    records = list(records)
    for record in records:
        if not isinstance(record["terms"], list) or not all(isinstance(t, str) for t in record["terms"]):
            raise ValueError("Each record must contain a list of labeled term strings.")
    known = {normalized(term) for term in known}
    nlp = spacy.load(MODELS[lang])
    add_term_pipeline(nlp, lexicons=lexicons, head_patterns=head_patterns, score_document=False, use_jieba=use_jieba)
    vocab = nlp.get_pipe("term_lexicon") if lexicons else None
    gold = {normalized(term) for record in records for term in record["terms"] if not vocab or not vocab.contains(term)} - known
    if not gold or k < 1:
        raise ValueError("Provide at least one labeled new term and a positive k.")
    texts = ((rec["text"], str(i)) for i, rec in enumerate(records))
    documents = list(nlp.pipe(texts, as_tuples=True))
    votes = Counter()
    for doc, _ in documents:
        for term, rank in doc._.sgrank_baseline.items():
            if term not in known and (not vocab or not vocab.contains(term)):
                votes[term] += 1 / (RRF_K + rank)
    baseline = sorted(votes, key=lambda term: (-votes[term], term))
    scores = {"textacy_sgrank": metrics(baseline, gold, k)}
    for algorithm in ALGORITHMS:
        ranking = [normalized(row["term"]) for row in rank_corpus(documents, algorithm, known)]
        scores[algorithm] = metrics(ranking, gold, k)
    return {"language": lang, "documents": len(documents), "gold_terms": len(gold), "k": k, "scores": scores}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gold", type=Path, help='UTF-8 JSONL, one {"text": ..., "terms": [...]} per line')
    parser.add_argument("--lang", choices=MODELS, required=True)
    parser.add_argument("--k", type=int, default=20)
    parser.add_argument("--known", type=Path, help="Exclude existing terms from predictions and gold")
    parser.add_argument("--lexicon", type=Path, action="append", default=[], help="Same domain lexicon as the extraction CLI")
    parser.add_argument("--head-patterns", action="store_true", help="Enable pre- and post-modifier candidates")
    parser.add_argument("--no-jieba", action="store_true", help="Evaluate without the second Chinese segmentation")
    args = parser.parse_args()
    with args.gold.open(encoding="utf-8-sig") as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    known = args.known.read_text(encoding="utf-8-sig").splitlines() if args.known else ()
    print(json.dumps(evaluate(records, args.lang, args.k, known, use_jieba=not args.no_jieba,
                              lexicons=args.lexicon, head_patterns=args.head_patterns), indent=2))


if __name__ == "__main__":
    main()
