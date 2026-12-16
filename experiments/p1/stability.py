"""Paired, uncached discovery experiment on selected T-028 sentences. No labels in prompts."""

import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

from backend import models
from backend.documents import SAMPLE, digest, read_units
from evaluate_relations import read_jsonl

from . import ground, structured
from .metrics import performance
from .propose import SINGLE, T028, WORK, fingerprint, load, save
from .reconcile import signature
from .selection import inventory, plan
from .telemetry import GENERATION, Recorder, append, monitor, probe

ARMS = ("prompt", "surface", "ids")
KEYS = ("P33_221", "P37_0", "P53_0", "P151_0")


def prompt(client, model, text):
    """Use the original seven-column format, checking all rows before accepting the response."""
    rows = models.qwen_json(client, model, SINGLE, text).get("rows")

    def ref(v):
        return isinstance(v, str) or (
            isinstance(v, list)
            and len(v) == 2
            and isinstance(v[0], str)
            and type(v[1]) is int
            and v[1] > 0
        )

    if not isinstance(rows, list) or any(
        not isinstance(r, list)
        or len(r) != 7
        or not all(ref(v) for v in r[:3])
        or r[3] not in ("肯定", "否定")
        or r[4] not in ("陈述", "计划", "条件", "观察", "测量")
        or not isinstance(r[5], list)
        or not all(ref(v) for v in r[5])
        or not ref(r[6])
        for r in rows
    ):
        raise structured.ProtocolError("schema")
    return rows


def trial(rec, model, seg, table, mode, n):
    key = seg["key"]
    if mode == "prompt":

        def invoke(client):
            return prompt(client, model, seg["text"])
    else:
        body = structured.payload(seg, table, mode, model)

        def invoke(client):
            return structured.request(client, body, client.log["attempt"] == 2)

    result = rec.call("qwen", mode, f"{key}/{n}", 1, len(seg["text"]), invoke)
    rows = (result if mode == "prompt" else (result or {}).get("relations")) or []
    errors, valid = [], []
    for row in rows:
        try:
            if mode == "prompt":
                aligned = ground.ground([key, *row], {key: seg})
                aligned.update(
                    corpus_version=seg["corpus_version"],
                    evidence=seg["document"] + "/" + seg["unit"],
                )
            else:
                aligned = structured.align(row, seg, table, mode)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        valid.append(fingerprint(signature(aligned)))
    return {
        "key": key,
        "mode": mode,
        "repeat": n,
        "result": result,
        "errors": errors,
        "rows": len(rows),
        "aligned": len(valid),
        "signatures": sorted(set(valid)),
    }


def summarize(folder):
    rows = read_jsonl(folder / "trials.jsonl")
    requests = read_jsonl(folder / "requests.jsonl")
    summary = {}
    for mode in ARMS:
        runs = [r for r in rows if r["mode"] == mode]
        req = [r for r in requests if r["source"] == mode]
        info = performance(req)
        groups = {key: [r for r in runs if r["key"] == key] for key in KEYS}
        if any(len(g) != 3 for g in groups.values()):
            raise ValueError("三轮对照数据不完整")
        # Failures and unalignable rows do not count as consistent empty results.
        stable = [
            key
            for key, g in groups.items()
            if all(r["result"] is not None and not r["errors"] for r in g)
            and all(r["signatures"] == g[0]["signatures"] for r in g)
        ]
        info.update(
            first_valid=sum("error" not in r for r in req if r["attempt"] == 1),
            final_valid=sum(r["result"] is not None for r in runs),
            aligned=sum(r["aligned"] for r in runs),
            invalid=Counter(e for r in runs for e in r["errors"]),
            stable_keys=stable,
            stable_nonempty=[key for key in stable if groups[key][0]["signatures"]],
            discovery_flags=sum(
                bool((r["result"] or {}).get("needs_discovery")) for r in runs
            )
            if mode == "ids"
            else None,
        )
        summary[mode] = info
    return summary


def run(folder):
    graph = load(WORK / "T-028-p0-live.json")
    if fingerprint(graph) != T028:
        raise ValueError("T-028 冻结版本不符")
    doc = next(iter(graph["documents"]))
    contents = SAMPLE.read_bytes()
    if digest(contents) != graph["documents"][doc]["digest"]:
        raise ValueError("T-028 原件与冻结版本不符")
    segs = [
        s
        for s in plan(graph, read_units(SAMPLE.name, contents), doc, selected=KEYS)
        if not s["skip"]
    ]
    tables = {s["key"]: inventory(s) for s in segs}
    if tuple(tables) != KEYS or not all(map(structured.usable, tables.values())):
        raise ValueError("对照输入不完整")
    folder.mkdir(parents=True, exist_ok=False)
    with models.model_client(trust_env=False) as client:
        origin, info = probe(client)
        generation = dict(GENERATION, max_tokens=structured.MAX_TOKENS)
        info.update(
            generation=generation,
            baseline=T028,
            keys=KEYS,
            version=structured.VERSION,
            prompt=SINGLE,
            structured=structured.BASE,
            instructions=structured.INSTRUCTIONS,
            retry=structured.RETRY,
            retry_roles=structured.ROLE_RETRY,
            inventory=fingerprint(tables),
        )
        save(folder / "run.json", info)
        start = perf_counter()
        rec = Recorder(client, folder, start, generation=generation)
        with monitor(origin, folder, start):
            for n in range(3):
                for s in segs:
                    for mode in ARMS[n:] + ARMS[:n]:
                        r = trial(
                            rec, info["qwen_model"], s, tables[s["key"]], mode, n + 1
                        )
                        append(folder / "trials.jsonl", r)
                        print(
                            n + 1, s["key"], mode, r["aligned"], r["rows"], flush=True
                        )
    save(folder / "comparison.json", summarize(folder))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="固定 T-028 四句，轮换三组顺序各重跑三次"
    )
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
