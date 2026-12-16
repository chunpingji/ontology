"""Frozen rules for resuming incomplete v1 tasks without mixing extractors."""

import re

RULES = {
    "用于促进": r"(?:用于|来)?促进|\b(?:promotes?|enhances?)\b",
    "抑制": r"抑制|\binhibits?\b",
    "包含": r"包含|含有|\b(?:contains?|includes?)\b",
    "属于": r"属于|\bis a(?:n)?\b",
    "表格属性": "",
}


def add_text(text, doc, local, rule_patterns, eid, relations):
    for sent in doc.sents:
        for label, pattern in rule_patterns:
            for verb in pattern.finditer(text, sent.start_char, sent.end_char):

                def adjacent(item, left, verb=verb):
                    between = (
                        text[item["end"] : verb.start()]
                        if left
                        else text[verb.end() : item["start"]]
                    )
                    return not re.search(r"[。；;，,！？!?]", between)

                left = [
                    m
                    for m in local
                    if sent.start_char <= m["start"]
                    and m["end"] <= verb.start()
                    and adjacent(m, True)
                ]
                right = [
                    m
                    for m in local
                    if verb.end() <= m["start"]
                    and m["end"] <= sent.end_char
                    and adjacent(m, False)
                ]
                if not left or not right:
                    continue
                subject = max(
                    left, key=lambda m: (bool(m["concept"]), m["end"], -m["start"])
                )
                obj = min(
                    right,
                    key=lambda m: (not bool(m["concept"]), m["start"], -m["end"]),
                )
                prefix = text[subject["end"] : verb.start()]
                relations.append(
                    dict(
                        subject=subject["node"],
                        predicate=label,
                        object=obj["node"],
                        subject_mention=subject["id"],
                        object_mention=obj["id"],
                        evidence=eid,
                        polarity="否定"
                        if re.search(r"并非|不会|未|不|\bnot\b", prefix, re.IGNORECASE)
                        else "肯定",
                        modality="推测"
                        if re.search(
                            r"可能|或许|\bmay\b|\bmight\b", prefix, re.IGNORECASE
                        )
                        else "陈述",
                    )
                )


def add_tables(document, by_cell, nodes, evidence, relations):
    for code, (unit, items) in by_cell.items():
        match = re.fullmatch(r"(T\d+)R(\d+)C(\d+)", code)
        table, row, col = match.groups()
        if row == "1" or col == "1":
            continue
        head = by_cell.get(table + "R1C" + col)
        first = by_cell.get(table + "R" + row + "C1")
        if not head or not first:
            continue

        def cell_node(cell):
            u, ms = cell
            exact = next((m for m in ms if m["text"] == u.text), None)
            if exact:
                return exact["node"]
            key = document + "/" + u.code
            nodes[key] = dict(id=key, name=u.text, type="表格单元", concept=None)
            return key

        eid = document + "/" + code
        for u in (unit, first[0], head[0]):
            evidence[document + "/" + u.code] = dict(
                document=document, unit=u.code, location=u.location, text=u.text
            )
        relations.append(
            dict(
                subject=cell_node(first),
                predicate=head[0].text,
                object=cell_node((unit, items)),
                evidence=eid,
                context=[
                    document + "/" + first[0].code,
                    document + "/" + head[0].code,
                ],
                polarity="肯定",
                modality="表格陈述",
            )
        )
