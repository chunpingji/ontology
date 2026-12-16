"""Source adapters for read-only graph results and authorized P1 batches."""

import hashlib
import json
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, StrictStr

from .type_api import check


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class StrictInput(BaseModel):
    class Config:
        extra = "forbid"


class Span(StrictInput):
    unit: StrictStr
    start: StrictInt | None
    end: StrictInt | None
    text: StrictStr


class Statement(StrictInput):
    subject: Span
    predicate: Span
    object: Span
    polarity: Literal["肯定", "否定"]
    modality: Literal["陈述", "表格陈述", "计划", "条件", "推测", "观察", "测量"]
    qualifiers: list[Span] = Field(max_items=100)
    conditions: list[Span] = Field(max_items=100)


def located(span, quotes):
    a, b = span["start"], span["end"]
    text = quotes.get(span["unit"], {}).get("text", "")
    return (
        type(a) is int
        and type(b) is int
        and 0 <= a < b <= len(text)
        and text[a:b] == span["text"]
        and bool(span["text"].strip())
    )


def validate_statement(value, quotes, structure=None):
    spans = [value["subject"], value["object"]]
    if not structure or structure != value["predicate"]:
        spans.append(value["predicate"])
    for span in [*spans, *value["conditions"], *value["qualifiers"]]:
        check(located(span, quotes), "主谓宾、条件和限定须选择本条证据中的完整原文区间")
    for i, first in enumerate(spans):
        for other in spans[:i]:
            check(
                first["unit"] != other["unit"]
                or first["end"] <= other["start"]
                or other["end"] <= first["start"],
                "主语、谓词和宾语区间不能重叠",
            )


def source_documents(con, domain, task=""):
    check(
        con.execute("SELECT 1 FROM domains WHERE id=?", (domain,)).fetchone(),
        "领域不存在",
        404,
    )
    return con.execute(
        """SELECT t.id AS task,t.library,t.version,t.config,td.document,td.name,td.graph,
                  d.digest,d.corpus_version,d.asset,d.number,d.name AS original_name
           FROM task_docs td JOIN tasks t ON t.id=td.task JOIN libraries l ON l.id=t.library
           JOIN document_sources d ON d.id=td.document AND d.domain=l.domain
           WHERE l.domain=? AND t.kind='graph' AND td.status='complete' AND td.graph IS NOT NULL
             AND (?='' OR t.id=?) ORDER BY t.seq DESC,td.document""",
        (domain, task, task),
    )


def units(con, doc, version):
    if version:
        original = {
            r["code"]: dict(r)
            for r in con.execute(
                "SELECT code,location,text FROM corpus_units WHERE version=?",
                (version,),
            )
        }
        if original:
            return original
    return {
        r["code"]: dict(r)
        for r in con.execute(
            "SELECT code,location,text FROM units WHERE document=?", (doc,)
        )
    }


def span(unit, data=None, fallback=""):
    data = data or {}
    return {
        "unit": unit,
        "start": data.get("start"),
        "end": data.get("end"),
        "text": data.get("text") or fallback,
    }


def unique_span(unit, text, quotes):
    raw = quotes.get(unit, {}).get("text", "")
    if text and raw.find(text) >= 0 and raw.find(text) == raw.rfind(text):
        start = raw.index(text)
        return {"unit": unit, "text": text, "start": start, "end": start + len(text)}
    return span(unit, fallback=text)


def entity(node, config):
    binding = node.get("ontology_binding") or node.get("class_binding") or {}
    key = binding.get("class_id") or node.get("type_id")
    item = config.get("type_catalog", {}).get(key) or {}
    active = bool(
        key
        and not binding.get("needs_review")
        and (
            key in (config.get("ontology") or {}).get("ancestors", {})
            or item.get("status") == "active"
        )
    )
    label = binding.get("class_name") or item.get("name") or node.get("type")
    return {
        "node": node.get("id"),
        "name": node.get("display_name") or node.get("name"),
        "concept": node.get("concept") or node.get("class_concept"),
        "type_id": key,
        "active": active,
        "type": label
        if active
        else (f"{label or key}（未生效）" if key else "类型未知"),
    }


class Document:
    def __init__(self, row, texts):
        self.row = row
        self.config = json.loads(row["config"])
        self.graph = json.loads(row["graph"])
        self.nodes = {n["id"]: n for n in self.graph["nodes"]}
        self.mentions = {m["id"]: m for m in self.graph["mentions"]}
        # A task may have been run with an older parser. Keep its own quoted
        # text and offsets together, even if a later corpus index differs.
        self.originals = texts
        self.texts = dict(texts)
        self.prefix = row["document"] + "/"
        for ref, quote in self.graph.get("evidence", {}).items():
            if ref.startswith(self.prefix):
                code = ref.removeprefix(self.prefix)
                self.texts[code] = {
                    "code": code,
                    "location": quote.get("location", ""),
                    "text": quote["text"],
                    "historical": texts.get(code, {}).get("text") != quote["text"],
                }

    def extract(self, record, source, batch=None):
        r = record
        main = r["evidence"].removeprefix(self.prefix)
        codes = [
            main,
            *[
                k.removeprefix(self.prefix)
                for k in [*r.get("predicate_evidence", []), *r.get("context", [])]
                if k.startswith(self.prefix)
            ],
        ]
        args, entities = {}, {}
        for side in ("subject", "object"):
            key = r.get(side)
            if source == "graph":
                node = self.nodes.get(key, {})
                mention = self.mentions.get(r.get(side + "_mention"))
                if mention:
                    codes.append(mention["unit"])
                    args[side] = span(mention["unit"], mention)
                    codes.extend(
                        c.removeprefix(self.prefix)
                        for c in mention.get("context", [])
                        if c.startswith(self.prefix)
                    )
                else:
                    code = (
                        key.removeprefix(self.prefix)
                        if key and key.startswith(self.prefix)
                        else main
                    )
                    if code not in codes:
                        code = main
                    args[side] = unique_span(code, node.get("name", ""), self.texts)
                entities[side] = entity(node, self.config)
            else:
                args[side] = span(main, key)
        texts = self.originals if source == "p1" else self.texts
        quotes = {k: texts[k] for k in dict.fromkeys(codes) if k in texts}
        kind = r.get("predicate_source")
        name = r.get("raw_predicate") or r.get("predicate") or ""
        if kind == "header" and r.get("predicate_evidence"):
            unit = r["predicate_evidence"][0].removeprefix(self.prefix)
            pred = unique_span(unit, name, quotes)
        elif kind == "structure":
            pred = span(main, fallback=name)
        elif (
            r.get("predicate_start") is not None and r.get("predicate_end") is not None
        ):
            kind = "text"
            a, b = r["predicate_start"], r["predicate_end"]
            text = quotes.get(main, {}).get("text", "")[a:b]
            pred = {
                "unit": main,
                "start": a,
                "end": b,
                "text": r.get("raw_predicate") or (text if source == "graph" else name),
            }
        else:
            kind = "legacy"
            pred = span(main, fallback=name)
        conditions = r.get("conditions") or (
            [r["condition"]] if r.get("condition") else []
        )
        value = dict(
            **args,
            predicate=pred,
            polarity=r.get("polarity") or "肯定",
            modality=r.get("modality") or "陈述",
            qualifiers=[span(main, x) for x in r.get("qualifiers", [])],
            conditions=[span(main, x) for x in conditions],
        )
        row = self.row
        ident = fingerprint([row["task"], row["document"], source, r["id"], batch])
        method = (
            "model"
            if source == "p1"
            else r.get("extraction_method")
            or ("diagnostic" if source == "pending" else "legacy")
        )
        return dict(
            id=ident,
            source=source,
            ref=r["id"],
            batch=batch,
            **{
                k: row[k]
                for k in (
                    "task",
                    "library",
                    "version",
                    "document",
                    "name",
                    "digest",
                    "corpus_version",
                    "asset",
                    "number",
                )
            },
            unit=main,
            method=method,
            kind=kind,
            reason=r.get("reason") or r.get("mapping_reason") or "",
            label=r.get("predicate"),
            mapping=r.get("mapping_status", "unmapped"),
            ontology=r.get("ontology_predicate"),
            ontology_name=r.get("ontology_predicate_name"),
            ontology_version=self.config.get("ontology_version"),
            class_revision=self.config.get("class_revision"),
            extractor=self.config.get("open_ie_version"),
            entities=entities,
            quotes=quotes,
            original=value,
            statement=value,
            status="unreviewed",
            revision=0,
            raw=r,
        )


def read_facts(con, domain, task=""):
    texts, latest, batches = {}, {}, defaultdict(list)
    for r in con.execute(
        """SELECT r.* FROM fact_reviews r JOIN tasks t ON t.id=r.task JOIN libraries l ON l.id=t.library
           WHERE l.domain=? AND (?='' OR t.id=?) AND r.revision=(
             SELECT MAX(revision) FROM fact_reviews WHERE fact=r.fact)""",
        (domain, task, task),
    ):
        latest[r["fact"]] = r
    for b in con.execute(
        """SELECT b.* FROM fact_imports b JOIN tasks t ON t.id=b.task JOIN libraries l ON l.id=t.library
           WHERE l.domain=? AND (?='' OR t.id=?) ORDER BY b.created""",
        (domain, task, task),
    ):
        batches[b["task"], b["document"]].append(b)
    for row in source_documents(con, domain, task):
        doc = row["document"]
        if doc not in texts:
            texts[doc] = units(con, doc, row["corpus_version"])
        source = Document(row, texts[doc])
        records = [(r, "graph", None) for r in source.graph["relations"]]
        records.extend(
            (r, "pending", None)
            for r in source.graph.get("relation_candidates", [])
            if r["status"] == "pending"
        )
        for batch in batches[row["task"], doc]:
            records.extend(
                (r, "p1", batch["batch"]) for r in json.loads(batch["proposals"])
            )
        for record, kind, batch_id in records:
            item = source.extract(record, kind, batch_id)
            event = latest.get(item["id"])
            if event:
                item.update(
                    revision=event["revision"],
                    status=event["action"],
                    statement=json.loads(event["snapshot"]),
                    note=event["note"],
                    actor=event["actor"],
                    reviewed=event["created"],
                )
            value = item["statement"]
            # Only exact original endpoint spans retain their task-time node and class links.
            item["entities"] = {
                side: next(
                    (
                        node
                        for k, node in item["entities"].items()
                        if value[side] == item["original"][k]
                    ),
                    entity({}, {}),
                )
                for side in ("subject", "object")
            }
            item["located"] = located(value["predicate"], item["quotes"])
            if value["predicate"] != item["original"]["predicate"]:
                item["kind"] = "text"
            if any(
                value[k] != item["original"][k]
                for k in ("subject", "predicate", "object")
            ):
                item.update(mapping="unmapped", ontology=None, ontology_name=None)
            yield item
