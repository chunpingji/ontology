"""Run every compiled property through the same sentence/occurrence pipeline."""

import argparse
from contextlib import closing
from pathlib import Path
from time import perf_counter

from backend import models, open_relations, semantic, store
from backend.documents import digest, read_units
from experiments.p1.propose import load

from . import compile as compiler


def focus_frames(units, plans):
    """Keep complete character evidence. Token boundaries never redefine the trigger."""
    from backend import nlp

    matches = {}
    for plan in plans:
        pattern = open_relations.literal_pattern(
            {"predicates": [plan["card"]["predicate"]]}
        )
        if pattern:
            for u in units:
                for m in pattern.finditer(u.text):
                    matches.setdefault(u.code, []).append(
                        (plan["key"], m.start(), m.end())
                    )
    frames = []
    pipelines = {}
    for u in units:
        if u.code not in matches:
            continue
        lang = nlp.language(u.text)
        parser = nlp.model(lang, False)
        pipelines[lang] = [
            parser.meta["name"],
            parser.meta["version"],
            parser.pipe_names,
        ]
        doc = parser(u.text)
        sentences = list(doc.sents)
        for key, a, b in matches[u.code]:
            hits = [s for s in sentences if s.start_char < b and s.end_char > a]
            if not hits:
                raise ValueError("spaCy 无法定位原文")
            first, last = hits[0].start_char, hits[-1].end_char
            span = doc.char_span(a, b, alignment_mode="expand")
            tokens = []
            for t in doc[hits[0].start : hits[-1].end]:
                tokens.append([t.i, t.text, t.pos_, t.dep_, t.head.i])
            data = {
                "focus": {
                    "before": u.text[first:a],
                    "expression": u.text[a:b],
                    "after": u.text[b:last],
                },
                "spacy": {
                    "columns": ["id", "text", "pos", "dep", "head"],
                    "tokens": tokens,
                    "focus_ids": [t.i for t in span],
                },
            }
            frames.append(
                {
                    "id": f"{key}-{u.code}-{a}",
                    "plan": key,
                    "unit": u.code,
                    "location": u.location,
                    "start": first,
                    "end": last,
                    "trigger_start": a,
                    "trigger_end": b,
                    "data": data,
                }
            )
    return {
        "pipelines": pipelines,
        "units": len(units),
        "frames": sorted(frames, key=lambda x: x["plan"]),
    }


def plans_from(folder):
    settings = load(folder / "catalog.json")
    plans = []
    for i, row in enumerate(settings["catalog"]["properties"], 1):
        key = f"R{i:02d}"
        plan = load(folder / "plans" / f"{key}.json")
        card = compiler.definition(row["property"], settings["catalog"]["classes"])
        if (
            key != plan["key"]
            or card != plan["card"]
            or row["status"] != plan["status"]
            or row["change_id"] != plan["change_id"]
            or plan["system"] != compiler.system(card, plan["generated"])
            or plan["response_format"] != compiler.contract(card)
            or not compiler.structured.validate(
                plan["generated"], compiler.AUTHOR_FORMAT["json_schema"]["schema"]
            )
        ):
            raise ValueError("标注提示、来源或 Schema 不一致 " + key)
        plans.append(plan)
    return settings, plans


def pin_document(db, settings, sha, library):
    """Only published mappings may be used in the independent post-extraction check."""
    from backend import nlp, ontology

    catalog = settings["catalog"]
    domain = catalog["domain"]
    with closing(compiler.connection(db)) as c:
        doc = c.execute(
            """SELECT d.id,d.corpus_version,d.library,l.version
        FROM document_sources d JOIN libraries l ON l.id=d.library
        WHERE d.digest=? AND l.id=? AND l.domain=?""",
            (sha, library, domain),
        ).fetchone()
        if not doc:
            raise ValueError("当前领域和词库中没有该原件")
        records = store.snapshot(c, library, doc["version"])
        config = ontology.pin(c, domain, library, records, True, True)
        preview = any(row["change_id"] for row in catalog["properties"])
        if compiler.read_catalog(c, domain, preview) != catalog:
            raise ValueError("当前本体已经变化，请重新生成提示词")
        semantic.annotate(records, semantic.task_types(c, library))
    index = {}
    for rec in records:
        for form in sorted(set(nlp.surfaces(rec))):
            index.setdefault(form, []).append(
                {
                    "concept": rec["id"],
                    "type_id": rec.get("type_id"),
                    "ontology_binding": config["bindings"].get(rec["id"]),
                }
            )
    return dict(doc), index


def extract(folder, source, db, library):
    settings, plans = plans_from(folder)
    if (
        models.model_config()["qwen_model"] != settings["model"]
        or settings["generation"] != compiler.GENERATION
    ):
        raise ValueError("模型或参数与当前实验不一致")
    src = source.read_bytes()
    sha = digest(src)
    doc, index = pin_document(db, settings, sha, library)
    units = read_units(source.name, src)
    batch = focus_frames(units, plans)
    batch["document"] = dict(doc, name=source.name, sha256=sha)
    compiler.write_once(folder / "inputs.json", batch)
    print(len(units), "units", len(batch["frames"]), "occurrences", flush=True)
    answers = folder / "answers"
    answers.mkdir(exist_ok=True)
    needed = set()
    with models.model_client(trust_env=False) as client:
        meter = compiler.Recorder(client, folder, perf_counter())
        for f in batch["frames"]:
            plan = next(p for p in plans if p["key"] == f["plan"])
            body = compiler.payload(
                settings["model"], plan["system"], f["data"], plan["response_format"]
            )
            path = answers / (f["id"] + ".json")
            if path.exists():
                response = load(path)
            else:
                response = compiler.ask(meter, f["id"], "extract", body)
                compiler.write_once(path, response)
            for r in response["relations"]:
                needed.update([r["subject"], r["object"]])
            print(
                f["id"],
                [
                    (r["subject"], r["object"], r["stance"])
                    for r in response["relations"]
                ],
                flush=True,
            )
    compiler.write_once(
        folder / "lookup.json", {k: index.get(k, []) for k in sorted(needed)}
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="对工作台文档逐谓词执行抽取")
    cli.add_argument("folder", type=Path)
    cli.add_argument("source", type=Path)
    cli.add_argument("--db", type=Path, default=compiler.DEFAULT_DB)
    cli.add_argument("--library", required=True)
    args = cli.parse_args()
    extract(args.folder, args.source, args.db, args.library)
