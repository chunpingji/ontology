"""Source-aligned diagnostics. Only final assertions may create graph edges."""

from collections import defaultdict


def fragment(text, span):
    if span is None:
        return None
    a, b = span
    if not 0 <= a < b <= len(text):
        return None
    return dict(start=a, end=b, text=text[a:b])


class Trace:
    def __init__(self, evidence, text, rows):
        self.evidence, self.text, self.rows = evidence, text, rows

    def record(
        self,
        stage,
        reason,
        predicate,
        subject=None,
        obj=None,
        *,
        status="excluded",
        source="句法",
        polarity=None,
        modality=None,
        **extra,
    ):
        a, b = predicate
        item = dict(
            status=status,
            stage=stage,
            reason=reason,
            sources=[source],
            evidence=self.evidence,
            predicate=self.text[a:b],
            predicate_start=a,
            predicate_end=b,
            predicate_source="text",
            subject=fragment(self.text, subject),
            object=fragment(self.text, obj),
            polarity=polarity,
            modality=modality,
            **extra,
        )
        item["missing"] = [k for k in ("subject", "object") if not item[k]]
        self.rows.append(item)


METHODS = {
    "rule": "规则",
    "open_ie": "开放抽取",
    "ontology": "本体引导",
    "table": "表格",
}


def finalize(document, version, rows, relations, mentions, evidence):
    by_id = {m["id"]: m for m in mentions}

    def argument(r, side):
        m = by_id.get(r.get(side + "_mention"))
        if m:
            return dict(
                text=m["text"],
                start=m["start"],
                end=m["end"],
                evidence=document + "/" + m["unit"],
            )
        key = r[side]
        if key in evidence:
            text = evidence[key]["text"]
            return dict(text=text, start=0, end=len(text), evidence=key)

    accepted = []
    positions = defaultdict(set)
    for r in relations:
        item = {
            k: r[k]
            for k in (
                "predicate_start",
                "predicate_end",
                "predicate_source",
                "predicate_evidence",
                "polarity",
                "modality",
                "evidence",
                "context",
                "condition",
                "qualifiers",
                "inherited",
                "reference",
                "measurements",
            )
            if k in r
        }
        item.update(
            status="accepted",
            stage="assertion",
            reason="原文证据充分",
            sources=r.get("sources", [METHODS[r["extraction_method"]]]),
            predicate=r.get("raw_predicate") or r["predicate"],
            subject=argument(r, "subject"),
            object=argument(r, "object"),
            relation=r["id"],
            missing=[],
        )
        accepted.append(item)
        if "predicate_start" in item:
            positions[r["evidence"]].add(item["predicate_start"])

    # A failed attempt and a successful retry have different diagnostic value.
    # Preserve the first reason, but flag that the predicate was recovered.
    for item in rows:
        if item["predicate_start"] in positions[item["evidence"]]:
            item["also_accepted"] = True
    result = accepted + rows
    for i, item in enumerate(result, 1):
        item.update(
            id=f"{document}/RC{i}",
            corpus_version=version,
            unit=evidence[item["evidence"]]["unit"],
        )
    return result
