import re
from collections import defaultdict
from functools import lru_cache

import spacy

import term_pipeline as pipeline

from . import (
    document_relations,
    graph_v1,
    link_quality,
    open_recovery,
    open_relations,
    relation_candidates,
    table_relations,
)
from . import relations as text_rules
from .models import supplement
from .relations import RULES


def language(text):
    return "zh" if re.search(r"[\u3400-\u9fff]", text) else "en"


def writings(record):
    name = record["name"]
    yield name, "中文" if language(name) == "zh" else "英文"
    if record.get("en"):
        yield record["en"], "英文"
    for form in record["forms"]:
        yield form["text"], form["language"]


def surfaces(record):
    return [text for text, _ in writings(record)]


def exact_writing(query, writing):
    return (
        query == writing
        if writing.isupper()
        else query.casefold() == writing.casefold()
    )


@lru_cache(maxsize=4)
def model(lang, terms, entries=()):
    nlp = spacy.load(pipeline.MODELS[lang])
    if terms:
        if entries:
            lexicon = nlp.add_pipe("term_lexicon", first=True)
            lexicon.extend(entries)
        pipeline.add_term_pipeline(
            nlp, head_patterns=True, assay_roles=lang == "zh", score_document=False
        )
    return nlp


def prepare(units, entries=()):
    groups = defaultdict(list)
    for u in units:
        groups[language(u.text)].append(u)
    parsed = []
    for lang, items in groups.items():
        nlp = model(lang, True, entries)
        for u, doc in zip(items, nlp.pipe((u.text for u in items), batch_size=16)):
            if lang == "zh" and entries:
                extend_attributes(doc)
            parsed.append((u, doc))
    return parsed


ATTRIBUTES = re.compile("便捷性?|便利性?|方便性?|安全性?|依从性|耐受性|舒适性|可接受性")


def extend_attributes(doc):
    """Recover attribute phrases even when 便捷 is split into 便 / 捷."""
    interior = pipeline.protected_interiors(doc)
    spans = {(s.start_char, s.end_char): s for s in doc.spans["term_candidates"]}
    for a, b, _ in doc._.lexicon_matches or ():
        if doc.text[a:b] not in {"给药", "服药", "用药"}:
            continue
        m = ATTRIBUTES.match(doc.text, b)
        if m and m.end() not in interior:
            span = doc.char_span(a, m.end())
            if span is not None:
                spans[a, m.end()] = span
    doc.spans["term_candidates"] = list(spans.values())


def rank_batch(parsed_docs, records, algorithm, suppressed=()):
    known = [word for r in records for word in surfaces(r)] + list(suppressed)
    groups = defaultdict(list)
    for document, parsed in parsed_docs.items():
        for u, doc in parsed:
            groups[doc.lang_].append((doc, (document, u.code)))
    by_doc = defaultdict(dict)
    for lang, group in groups.items():
        ranked = {
            pipeline.normalized(r["term"]): r
            for r in pipeline.rank_corpus(
                group, algorithm, known, exclude_lexicon=False
            )
        }
        for doc, (document, code) in group:
            offsets = {(s.start_char, s.end_char) for s in doc.spans["term_candidates"]}
            protected = {(a, b) for a, b, _ in doc._.lexicon_matches or ()}
            offsets.update(protected)
            interior = pipeline.protected_interiors(doc)
            offsets.update((a, b) for a, b, _ in doc._.zh_noun_phrases or ())
            for key in ["head_mentions", "assay_mentions"]:
                offsets.update(
                    (item["start"], item["end"]) for item in getattr(doc._, key) or ()
                )
            for a, b in sorted(offsets):
                if a in interior or b in interior:
                    continue
                word = doc.text[a:b]
                row = ranked.get(pipeline.normalized(word))
                if row:
                    by_doc[document][code, a, b] = (
                        word,
                        "中文" if lang == "zh" else "英文",
                        row["score"],
                        "spaCy · textacy · PyATE"
                        + (" · 词表保护" if (a, b) in protected else ""),
                        {
                            k: row[k]
                            for k in (
                                "algorithm",
                                "pyate_score",
                                "textacy_docs",
                                "matches",
                            )
                        },
                    )
    return by_doc


def add_model_results(hits, units, records, config, parsed=(), suppressed=()):
    known = {pipeline.normalized(s) for r in records for s in surfaces(r)}
    known.update(pipeline.normalized(s) for s in suppressed)
    interior = {u.code: pipeline.protected_interiors(doc) for u, doc in parsed}
    for proposal in supplement(units, config):
        key = proposal["unit"], proposal["start"], proposal["end"]
        blocked = interior.get(key[0], ())
        if key[1] in blocked or key[2] in blocked:
            continue
        term = proposal["term"]
        if pipeline.normalized(term) in known or (
            proposal["decision"] == "reject" and key not in hits
        ):
            continue
        existing = hits.get(key)
        advice = dict(existing[4]) if existing else {}
        advice.update(
            {k: proposal[k] for k in ("decision", "probabilities", "type", "basis")}
        )
        method = (existing[3] + " · " if existing else "") + "Qwen4 · Decider"
        hits[key] = (
            term,
            "中文" if language(term) == "zh" else "英文",
            existing[2] if existing else 0,
            method,
            advice,
        )


def phrase_pattern(word):
    left = r"(?<![A-Za-z0-9_])" if word[0].isascii() and word[0].isalnum() else ""
    right = r"(?![A-Za-z0-9_])" if word[-1].isascii() and word[-1].isalnum() else ""
    return re.compile(
        left + re.escape(word) + right, 0 if word.isupper() else re.IGNORECASE
    )


def graph(
    document,
    units,
    records,
    predicates,
    entity_types=None,
    *,
    rules_version=text_rules.VERSION,
    open_ie_version=open_relations.VERSION,
    corpus_version=None,
    extraction_mode="rules",
    ontology=None,
):
    legacy = rules_version == "v1"
    if open_ie_version not in ("1", "2", "3"):
        raise ValueError("不支持该任务的开放抽取版本")
    enhanced = not legacy and open_ie_version in ("2", "3")
    current = not legacy and open_ie_version == "3"
    contextual = current and extraction_mode in ("open", "hybrid")
    if contextual:
        units = list(units)
    if not legacy and rules_version != text_rules.VERSION:
        raise ValueError("不支持的图谱规则版本")
    if extraction_mode not in {"rules", "open", "hybrid", "ontology"} or (
        legacy and extraction_mode != "rules"
    ):
        raise ValueError("不支持的关系抽取方式")
    known = {
        s.casefold()
        for p in (ontology or {}).get("predicates", [])
        for s in p["expressions"]
    }
    phrase_guide = (
        open_relations.literal_pattern(ontology)
        if ontology and extraction_mode in ("hybrid", "ontology")
        else None
    )
    bindings = (ontology or {}).get("bindings", {})
    rules = graph_v1.RULES if legacy else RULES
    forms = defaultdict(set)
    names = {r["id"]: r for r in records}
    for r in records:
        for word in surfaces(r):
            forms[word].add(r["id"])
    patterns = [(phrase_pattern(word), ids) for word, ids in forms.items()]
    nodes, mentions, relations, evidence = {}, [], [], {}
    definitions = {}
    rule_patterns = [
        (p, re.compile(rules[p], re.IGNORECASE)) for p in predicates if rules[p]
    ]
    by_cell = {}
    diagnostics = []
    for unit in units:
        text = unit.text
        table = unit.code.startswith("T")
        if table:
            by_cell[unit.code] = (unit, [])
        if not legacy and (
            not text_rules.meaningful(text)
            or (table and re.fullmatch(r"\s*[A-Za-z]\s*", text))
        ):
            continue
        doc = model(language(text), False)(text)
        matched = defaultdict(set)
        for pattern, ids in patterns:
            for m in pattern.finditer(text):
                matched[m.span()].update(ids)
        for entity in doc.ents:
            if not legacy and (
                entity.label_ in text_rules.MEASURE_LABELS
                or len(entity.text.strip()) < 2
            ):
                continue
            matched.setdefault((entity.start_char, entity.end_char), set())
        for m in re.finditer(r"\b[A-Z][A-Z0-9-]{1,9}\b", text):
            matched.setdefault(m.span(), set())
        if enhanced and unit.code.startswith("P"):
            for span in open_recovery.property_codes(text):
                matched[span] = set()
        local = []
        for (a, b), ids in sorted(
            matched.items(), key=lambda kv: (kv[0][0], -kv[0][1])
        ):
            word = text[a:b]
            if not legacy:
                if not text_rules.meaningful(word):
                    continue
                if not ids and any(
                    x <= a and b <= y and options for (x, y), options in matched.items()
                ):
                    continue
                if ids and any(m["concept"] in ids and m["end"] >= b for m in local):
                    continue
            previous = next(
                (
                    v
                    for v in reversed(local)
                    if v["concept"] in ids
                    and re.fullmatch(r"\s*[(（]\s*", text[v["end"] : a])
                    and re.match(r"\s*[)）]", text[b:])
                ),
                None,
            )
            if previous:
                definitions[word] = previous["concept"]
            audit = {}
            choices = sorted(ids)
            if legacy:
                concept = next(iter(ids)) if len(ids) == 1 else definitions.get(word)
                if concept not in ids:
                    concept = None
            elif current and ids:
                concept, choices, audit = link_quality.choose(
                    word, ids, definitions, names
                )
            else:
                concept = text_rules.resolve(word, ids, definitions, names)
            mid = f"{document}/{unit.code}/{a}-{b}"
            nid = concept or mid
            category = (
                names[concept]["type"] if concept else "待消歧" if choices else "未链接"
            )
            nodes.setdefault(
                nid,
                {
                    "id": nid,
                    "name": names[concept]["name"] if concept else word,
                    "type": category,
                    "type_id": names[concept].get("type_id") if concept else None,
                    "concept": concept,
                },
            )
            item = dict(
                id=mid,
                node=nid,
                concept=concept,
                choices=choices,
                **audit,
                text=word,
                unit=unit.code,
                start=a,
                end=b,
                document=document,
            )
            local.append(item)
        eid = document + "/" + unit.code
        start = len(relations)
        checkpoint = len(diagnostics)
        trace = (
            relation_candidates.Trace(eid, text, diagnostics)
            if enhanced and unit.code.startswith("P")
            else None
        )
        if table:
            by_cell[unit.code] = (unit, local)
        if legacy:
            graph_v1.add_text(text, doc, local, rule_patterns, eid, relations)
        else:
            guided = (
                list(
                    text_rules.assertions(
                        doc,
                        local,
                        rule_patterns,
                        eid,
                        exclude_questions=ontology is not None
                        or extraction_mode != "rules",
                    )
                )
                if local and extraction_mode in ("rules", "hybrid")
                else []
            )
            relations.extend(guided)
            if phrase_guide and unit.code.startswith("P"):
                first = len(relations)
                open_relations.add(
                    doc,
                    local,
                    nodes,
                    relations,
                    eid,
                    document,
                    unit.code,
                    guided,
                    known,
                    pattern=phrase_guide,
                    trace=trace,
                )
                guided.extend(relations[first:])
            if extraction_mode in ("open", "hybrid") and unit.code.startswith("P"):
                open_relations.add(
                    doc,
                    local,
                    nodes,
                    relations,
                    eid,
                    document,
                    unit.code,
                    guided,
                    () if (ontology or {}).get("schema") else known,
                    trace=trace,
                    contextual=contextual,
                )
            if trace and len(relations) > start:
                if current:
                    relations[start:] = document_relations.check_scope(
                        text, relations[start:], trace, local
                    )
                relations[start:] = open_recovery.guard(
                    text, relations[start:], trace, local
                )
        mentions.extend(local)
        if local or len(diagnostics) > checkpoint:
            evidence[eid] = {
                "document": document,
                "unit": unit.code,
                "location": unit.location,
                "text": text,
            }
    if contextual:
        document_relations.bind_document(
            document, units, nodes, mentions, relations, diagnostics, evidence
        )
    observations = []
    codes = None
    if enhanced and by_cell:
        codes = table_relations.register_codes(
            document, corpus_version, units, by_cell, nodes, evidence, mentions
        )
    if "表格属性" in predicates:
        if legacy:
            graph_v1.add_tables(document, by_cell, nodes, evidence, relations)
        else:
            table_relations.extract(
                document, by_cell, nodes, evidence, relations, observations, codes=codes
            )
    if current:
        for node in nodes.values():
            cls = node.get("class_concept")
            if cls and cls in nodes:
                node["type_id"] = nodes[cls].get("type_id")
                node["class_name"] = nodes[cls]["name"]
                if cls in bindings:
                    node["class_binding"] = bindings[cls]
    if entity_types:
        observations = []
        nodes = {
            k: n
            for k, n in nodes.items()
            if n["type"] in entity_types
            or nodes.get(n.get("class_concept"), {}).get("type") in entity_types
        }
        mentions = [m for m in mentions if m["node"] in nodes]
        relations = [
            r for r in relations if r["subject"] in nodes and r["object"] in nodes
        ]
        locations = {document + "/" + m["unit"] for m in mentions}
        for m in mentions:
            locations.update(m.get("context", []))
        for r in relations:
            locations.update([r["evidence"], *r.get("context", [])])
        evidence = {k: v for k, v in evidence.items() if k in locations}
    for key, binding in bindings.items():
        if key in nodes:
            nodes[key]["ontology_binding"] = binding
    for i, r in enumerate(relations, 1):
        r["id"] = f"{document}/R{i}"
        if enhanced or ontology is not None or extraction_mode != "rules":
            r.setdefault("extraction_method", "table" if r.get("context") else "rule")
            if enhanced:
                r.setdefault("predicate_source", "text")
            if r.get("predicate_source") == "structure":
                r.update(
                    raw_predicate=None,
                    ontology_predicate=None,
                    ontology_version=None,
                    mapping_status="unmapped",
                )
                continue
            r["raw_predicate"] = (
                evidence[r["evidence"]]["text"][
                    r["predicate_start"] : r["predicate_end"]
                ]
                if "predicate_start" in r
                else r["predicate"]
            )
            open_relations.map_predicate(r, nodes, ontology)
    result = {
        "nodes": list(nodes.values()),
        "mentions": mentions,
        "relations": relations,
        "evidence": evidence,
    }
    if observations:
        result["table_observations"] = observations
    if enhanced and not entity_types:
        result["relation_candidates"] = relation_candidates.finalize(
            document, corpus_version, diagnostics, relations, mentions, evidence
        )
    return result
