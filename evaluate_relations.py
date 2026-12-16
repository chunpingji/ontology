"""Evaluate exported graphs only within the annotated excerpts.

Each JSONL row defines a closed interval of evaluation in its original unit.
An omitted argument is explicit (null), never a wildcard. Repeated terms are
located within the excerpt. A pending item is not eligible for admission.
"""

import argparse
import json
from pathlib import Path

from backend.documents import ROOT, SAMPLE, Unit, digest, read_units

EXAMPLES = ROOT / "examples"


def read_jsonl(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf8").splitlines()
        if line.strip()
    ]


def fraction(hits, total):
    return f"{hits}/{total}" if total else None


def reference(row, target, base):
    subject, predicate, obj, *meta = target
    opts = meta[0] if meta else {}

    def span(value):
        if value is None:
            return None
        if isinstance(value, list):
            label, index = value
            if not row["excerpt"].startswith(label, index):
                raise ValueError(f"标注区间未对齐 {row}")
            return base + index, base + index + len(label)
        if row["excerpt"].count(value) != 1:
            raise ValueError(f"标注片段内应能唯一定位 {value!r}，请调整片段 {row}")
        pos = base + row["excerpt"].index(value)
        return pos, pos + len(value)

    return (
        row["unit"],
        span(subject),
        span(predicate),
        span(obj),
        opts.get("polarity", "肯定"),
        opts.get("modality", "陈述"),
        span(opts.get("condition")),
        span(opts.get("qualifier")),
    )


def score(g, units, annotations):
    """Compare raw spans, direction, polarity, modality and required context."""
    texts = {unit.code: unit.text for unit in units}
    windows, gold, review, mappings = [], set(), set(), {}
    for row in annotations:
        text, quote = texts[row["unit"]], row["excerpt"]
        if text.count(quote) != 1:
            raise ValueError(f"标注与语料不一致 {row}")
        start = text.index(quote)
        windows.append((row["unit"], start, start + len(quote)))
        for key, items in (("facts", gold), ("pending", review)):
            for target in row.get(key, []):
                signature = reference(row, target, start)
                items.add(signature)
                if (
                    key == "facts"
                    and len(target) > 3
                    and "ontology_predicate" in target[3]
                ):
                    mappings[signature] = target[3]["ontology_predicate"]

    mentions = {m["id"]: m for m in g["mentions"]}
    final, pending, exact, positions = set(), set(), 0, set()
    mapped = {}
    rows = [(r, True) for r in g["relations"]]
    rows.extend(
        (c, False) for c in g.get("relation_candidates", []) if c["status"] == "pending"
    )
    for r, admitted in rows:
        if "predicate_start" not in r:
            continue
        evidence = g["evidence"][r["evidence"]]
        unit = evidence["unit"]
        p = (r["predicate_start"], r["predicate_end"])
        if not any(u == unit and a <= p[0] < p[1] <= b for u, a, b in windows):
            continue
        text = texts[unit]
        checks = [
            text == evidence["text"],
            text[slice(*p)]
            == (
                r.get("raw_predicate") or text[slice(*p)]
                if admitted
                else r["predicate"]
            ),
        ]

        def span(item, checks=checks, text=text, unit=unit):
            if not item:
                return None
            a, b = item["start"], item["end"]
            checks.append(text[a:b] == item["text"] and item.get("unit", unit) == unit)
            return a, b

        left, right = [
            span(mentions[r[side + "_mention"]] if admitted else r[side])
            for side in ("subject", "object")
        ]
        condition = span(r.get("condition"))
        qualifiers = [span(item) for item in r.get("qualifiers", [])]
        # Extra context is allowed. A required qualifier must have its own span.
        key = (unit, left, p, right, r["polarity"], r["modality"], condition)
        qualifier = next((q for q in qualifiers if (*key, q) in gold | review), None)
        signature = (*key, qualifier)
        if admitted and signature not in final:
            exact += int(all(checks))
            positions.add((unit, p))
            if r.get("mapping_status") == "mapped" and signature in mappings:
                mapped[signature] = r.get("ontology_predicate")
        (final if admitted else pending).add(signature)
    report = dict(
        excerpts=len(windows),
        candidate_recall=fraction(
            len((pending | final) & (gold | review)), len(gold | review)
        )
        if "relation_candidates" in g
        else None,
        review_recall=fraction(len(pending & review), len(review))
        if "relation_candidates" in g
        else None,
        precision=fraction(len(final & gold), len(final)),
        recall=fraction(len(final & gold), len(gold)),
        evidence_spans=fraction(exact, len(final)),
        mapping_accuracy=fraction(
            sum(mappings[s] == v for s, v in mapped.items()), len(mapped)
        ),
        predicate_positions=len(positions),
        missed=sorted({f"{u} {texts[u][slice(*p)]}" for u, _, p, *_ in gold - final}),
    )
    if "T6R2C2" in texts:
        expected = {(f"T5R{i + 2}C2", chr(65 + i)) for i in range(7)} | {
            (f"T6R2C{i + 2}", chr(65 + i)) for i in range(7)
        }
        actual = {
            (m["unit"], m["text"])
            for m in mentions.values()
            if texts[m["unit"]][m["start"] : m["end"]] == m["text"]
        }
        report["table_code_recall"] = fraction(len(expected & actual), len(expected))
    return report


def evaluate(path, labels):
    graph = json.loads(path.read_text(encoding="utf8"))
    content = SAMPLE.read_bytes()
    if len(graph["documents"]) != 1 or next(iter(graph["documents"].values()))[
        "digest"
    ] != digest(content):
        raise ValueError("需要原始样例文档的单文档图谱导出")
    return score(
        graph,
        read_units(SAMPLE.name, content),
        [r for r in labels if r["source"] == "sample"],
    )


def comparison(labels):
    from backend import nlp

    for source in ("hvac-zh", "water-zh", "hvac-en", "packaging-check"):
        if source == "packaging-check":
            doc = EXAMPLES / "packaging-check.txt"
            units = read_units(doc.name, doc.read_bytes())
        else:
            units = [
                Unit(f"P{i}", source, r["text"])
                for i, r in enumerate(read_jsonl(EXAMPLES / (source + ".jsonl")))
            ]
        for version in ("1", "2", "3"):
            g = nlp.graph(
                "holdout",
                units,
                [],
                [],
                extraction_mode="open",
                open_ie_version=version,
            )
            yield (
                f"{source} v{version}",
                score(g, units, [r for r in labels if r["source"] == source]),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按标注的原文范围评测关系抽取")
    parser.add_argument("graphs", type=Path, nargs="*", help="单文档任务导出的 JSON")
    parser.add_argument(
        "--labels", type=Path, default=EXAMPLES / "relations-baseline.jsonl"
    )
    parser.add_argument(
        "--holdout", action="store_true", help="比较中英文样例，关闭词库和本体"
    )
    args = parser.parse_args()
    labels = read_jsonl(args.labels)
    results = {str(path): evaluate(path, labels) for path in args.graphs}
    if args.holdout or not args.graphs:
        results.update(comparison(labels))
    print(json.dumps(results, ensure_ascii=False, indent=2))
