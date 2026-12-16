"""Opt-in sidecar for completed P0 tasks. Only the result folder and local cache are writable."""

import argparse
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from backend import models
from backend.documents import SAMPLE, digest, read_units
from evaluate_relations import read_jsonl

from . import structured
from .judge import CHECKS, claim, decision
from .metrics import hardware, performance, thinking_retries
from .propose import T028, WORK, fingerprint, load, save
from .review import export
from .selection import inventory, plan
from .telemetry import Recorder, append, monitor, probe

VERSION = "p1.3.1"


def source(args):
    if args.task:
        with closing(
            sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        ) as con:
            rows = con.execute(
                """SELECT td.graph,d.id,d.name,d.content,d.digest,d.corpus_version
                FROM tasks t JOIN task_docs td ON t.id=td.task JOIN document_sources d ON td.document=d.id
                WHERE t.id=? AND t.kind='graph' AND td.status='complete' AND (?='' OR td.document=?)""",
                (args.task, args.document, args.document),
            ).fetchall()
        if len(rows) != 1:
            raise ValueError("请选择一个已完成的图谱任务文档，多文档时指定 --document")
        raw, doc, name, content, sha, version = rows[0]
        graph = json.loads(raw)
        graph["documents"] = {
            doc: {"name": name, "digest": sha, "corpus_version": version}
        }
    else:
        graph = load(args.graph)
        if args.graph == WORK / "T-028-p0-live.json" and fingerprint(graph) != T028:
            raise ValueError("T-028 冻结导出已变化")
        if not args.document and len(graph["documents"]) != 1:
            raise ValueError("多文档图谱需要 --document")
        doc = args.document or next(iter(graph["documents"]))
        name, content = args.input.name, args.input.read_bytes()
        sha = graph["documents"][doc]["digest"]
    if digest(content) != sha:
        raise ValueError("图谱与原件摘要不同")
    if "relation_candidates" not in graph:
        raise ValueError("需要包含完整抽取诊断的 P0 图谱")
    units = read_units(name, content)
    if sha == "6224709f3556d047e99274e42bba9a195ab31c34ca1cca56976271d72f6a84a4":
        # T-028 fixed experimental scope excludes the cover and bibliography.
        units = [
            u for u in units if u.code.startswith("P") and 15 <= int(u.code[1:]) < 154
        ]
    texts = {u.code: u.text for u in units}
    for code, text in texts.items():
        ev = graph["evidence"].get(f"{doc}/{code}")
        if ev and ev["text"] != text:
            raise ValueError(f"{code} 证据与原件不同")
    return graph, doc, units


class Calls:
    def __init__(self, recorder, info, cache, refresh=False):
        self.rec = recorder
        self.info = info
        self.cache = cache
        self.refresh = refresh
        self.events = []
        self.blocked = set()

    def cached(self, stage, key, signature, invoke, validate):
        path = self.cache / stage / (fingerprint(signature) + ".json")
        event = {"stage": stage, "key": key, "cache_key": path.stem}
        self.events.append(event)
        if path.is_file() and not self.refresh:
            try:
                saved = load(path)
                value = saved["value"]
                if saved["hash"] == fingerprint([path.stem, value]) and validate(value):
                    event["status"] = "cached"
                    return value
            except (KeyError, ValueError, TypeError, AttributeError):
                pass
        if self.rec.remaining == 0 or stage in self.blocked:
            event["status"] = (
                "budget" if self.rec.remaining == 0 else "endpoint_disabled"
            )
            return None
        value = invoke()
        last = self.rec.log
        if value is None or not validate(value):
            code = last.get("status")
            if code in (400, 401, 403, 404, 422):
                self.blocked.add(stage)
            event.update(status="failed", error=last.get("error", "invalid"), http=code)
            return None
        event["status"] = "ok"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{uuid4().hex}.tmp")
        save(temp, {"hash": fingerprint([path.stem, value]), "value": value})
        temp.replace(path)
        return value

    def qwen(self, seg, table, mode):
        body = structured.payload(seg, table, mode, self.info["qwen_model"])
        if "generation" in self.info:
            body.update(self.info["generation"])
        key = f"{seg['key']}/{mode}"
        thinking_on_failure = self.info.get("thinking_on_failure", True)
        signature = [
            VERSION,
            thinking_on_failure,
            sorted(structured.THINKING_ERRORS),
            structured.VERSION,
            structured.correction(body["response_format"]["json_schema"]["schema"]),
            self.info.get("qwen"),
            body,
            seg["document"],
            seg["corpus_version"],
            seg["key"],
            table,
        ]
        return self.cached(
            "qwen",
            key,
            signature,
            lambda: self.rec.call(
                "qwen",
                seg["document"],
                key,
                1,
                len(seg["text"]),
                lambda client: structured.request(
                    client,
                    body,
                    client.log["attempt"] > 1,
                    thinking_retry=thinking_on_failure
                    and client.log.get("retry_reason") in structured.THINKING_ERRORS,
                ),
            ),
            lambda value: structured.validate(
                value, body["response_format"]["json_schema"]["schema"]
            ),
        )

    def judge(self, seg, row):
        data = claim(row)
        data["句内主谓宾区间"] = [
            [m["start"] - seg["offset"], m["end"] - seg["offset"]]
            for m in (
                row["subject"],
                {"start": row["predicate_start"], "end": row["predicate_end"]},
                row["object"],
            )
        ]
        signature = [
            self.info.get("decider"),
            self.info["decider_model"],
            self.info["decider_protocol"],
            CHECKS,
            seg["document"],
            seg["corpus_version"],
            seg["key"],
            seg["text"],
            data,
        ]
        return self.cached(
            "decider",
            row["id"],
            signature,
            lambda: decision(
                self.rec, "decider", seg["document"], row["id"], seg["text"], data, True
            ),
            lambda value: (
                isinstance(value, dict)
                and value.get("choice") in ("accept", "review", "reject")
                and set(value.get("checks", {})) == set(CHECKS)
            ),
        )


def discover(seg, calls, mode, *, table=None):
    if table is None:
        table = inventory(seg) if mode == "ids" else {}
    modes = [mode if mode != "ids" or structured.usable(table) else "open"]
    records = []
    for method in modes:
        value = calls.qwen(seg, table if method == "ids" else {}, method)
        records.append({"mode": method, "reply": value, "request": calls.events[-1]})
        if value and value.get("needs_discovery"):
            modes.append("open")
    return {"key": seg["key"], "table": table, "records": records}


def process(seg, raw, calls):
    from .reconcile import reconcile

    candidates = []
    for record in raw["records"]:
        for n, row in enumerate((record["reply"] or {}).get("relations", [])):
            method = record["mode"]
            c = {"id": f"{seg['document']}/{seg['key']}/{method}/{n}", "method": method}
            try:
                c.update(structured.align(row, seg, raw["table"], method))
            except ValueError as exc:
                c.update(kind="invalid", reason=str(exc), raw=row)
            candidates.append(c)
    reconcile(seg, candidates)
    for c in candidates:
        if c["kind"] == "novel":
            answer = calls.judge(seg, c)
            c["decision"] = answer["choice"] if answer else "review"
            c["check"] = answer
            c["request"] = calls.events[-1]
    return candidates


def record_segment(folder, s, raw, calls, propose_only=False):
    append(folder / "proposals.jsonl", raw)
    rows = [] if propose_only else process(s, raw, calls)
    outcomes = [r["request"]["status"] for r in raw["records"]] + [
        c["request"]["status"] for c in rows if "request" in c
    ]
    status = (
        "unprocessed"
        if all(v in ("budget", "endpoint_disabled") for v in outcomes)
        else "partial"
        if set(outcomes) - {"cached", "ok"}
        else "complete"
        if any(r["reply"]["relations"] for r in raw["records"])
        else "empty"
    )
    append(
        folder / "results.jsonl",
        {
            "key": s["key"],
            "status": status,
            "reasons": s["reasons"],
            "text": s["text"],
            "offset": s["offset"],
            "rows": rows,
        },
    )
    return status, rows


def run(args):
    graph, doc, units = source(args)
    folder = args.folder
    segments = plan(
        graph,
        units,
        doc,
        selected=args.units,
        explore=args.explore,
        all_sentences=args.all,
        seed=args.seed,
    )
    selected = [s for s in segments if not s["skip"]]
    meta = graph["documents"][doc]
    identity = fingerprint(
        [
            structured.VERSION,
            doc,
            meta["corpus_version"],
            meta["digest"],
            [(s["key"], s["text"]) for s in selected],
        ]
    )
    previous = {}
    if args.replay:
        manifest = load(args.replay / "run.json")
        if manifest["identity"] != identity or manifest["mode"] != args.mode:
            raise ValueError("回放句子或来源版本不一致")
        path = args.replay / "proposals.jsonl"
        if load(args.replay / "summary.json")["proposals_sha256"] != digest(
            path.read_bytes()
        ):
            raise ValueError("回放提议摘要不符")
        records = read_jsonl(path)
        previous = {r["key"]: r for r in records}
        if len(previous) != len(records) or list(previous) != [
            s["key"] for s in selected
        ]:
            raise ValueError("回放请求不完整")
        for r in records:
            for call in r["records"]:
                if call["reply"] is not None and not structured.validate(
                    call["reply"], structured.schema(call["mode"], r["table"])
                ):
                    raise ValueError("回放内容不符合原有约束")
    folder.mkdir(parents=True, exist_ok=False)
    save(
        folder / "plan.json",
        [
            {k: s[k] for k in ("unit", "offset", "key", "skip", "reasons")}
            for s in segments
        ],
    )
    if args.plan_only:
        print("selected", len(selected), "/", len(segments))
        return
    for name in ("results", "proposals", "requests", "hardware"):
        (folder / (name + ".jsonl")).touch()
    with models.model_client(trust_env=False) as client:
        origin, info = probe(client)
        info["generation"] = dict(info["generation"], max_tokens=structured.MAX_TOKENS)
        info.update(
            identity=identity,
            source=doc,
            corpus_version=graph["documents"][doc]["corpus_version"],
            digest=meta["digest"],
            task=args.task,
            seed=args.seed,
            explore=args.explore,
            units=args.units,
            all_sentences=args.all,
            propose_only=args.propose_only,
            refresh=args.refresh,
            prompt=structured.BASE,
            instructions=structured.INSTRUCTIONS,
            retry_prompt=structured.RETRY,
            retry_roles=structured.ROLE_RETRY,
            graph=fingerprint(graph),
            mode=args.mode,
            version=VERSION,
            protocol_version=structured.VERSION,
            thinking_on_failure=True,
            thinking_errors=sorted(structured.THINKING_ERRORS),
            budget=args.budget,
            replay=str(args.replay) if args.replay else None,
        )
        save(folder / "run.json", info)
        start = perf_counter()
        rec = Recorder(client, folder, start, args.budget)
        calls = Calls(rec, info, args.cache, args.refresh)
        with monitor(origin, folder, start):
            for s in selected:
                raw = previous[s["key"]] if previous else discover(s, calls, args.mode)
                status, rows = record_segment(folder, s, raw, calls, args.propose_only)
                print(s["key"], status, len(rows), len(rec.history), flush=True)
        elapsed = perf_counter() - start
    finish(folder, segments, calls, elapsed, args.propose_only)


def finish(folder, segments, calls, elapsed, propose_only=False):
    rec = calls.rec
    results = read_jsonl(folder / "results.jsonl")
    states = [r["status"] for r in results]
    candidates = [c for r in results for c in r["rows"]]
    save(folder / "calls.json", calls.events)
    summary = {
        "segments": len(segments),
        "selected": len(results),
        "states": Counter(states),
        "elapsed": elapsed,
        "proposals_sha256": digest((folder / "proposals.jsonl").read_bytes()),
        "results_sha256": digest((folder / "results.jsonl").read_bytes()),
        "skip": Counter(s["skip"] for s in segments if s["skip"]),
        "kinds": Counter(c["kind"] for c in candidates),
        "decisions": Counter(c["decision"] for c in candidates if "decision" in c),
    }
    for stage in ("qwen", "decider"):
        req = [r for r in rec.history if r["stage"] == stage]
        summary[stage] = performance(req)
        summary[stage]["first_valid"] = sum(
            r["attempt"] == 1 and "error" not in r for r in req
        )
        summary[stage]["final_valid"] = (
            summary[stage]["calls"] - summary[stage]["failures"]
        )
        summary[stage]["outcomes"] = Counter(
            e["status"] for e in calls.events if e["stage"] == stage
        )
        if stage == "qwen":
            if calls.info.get("thinking_on_failure", True):
                summary[stage]["thinking_retries"] = thinking_retries(req)
            summary[stage]["host"] = hardware(
                read_jsonl(folder / "hardware.jsonl"), req
            )
    if not propose_only:
        summary["review"] = export(folder)
    save(folder / "summary.json", summary)
    print(summary["states"], summary["kinds"], summary["decisions"], round(elapsed, 2))


def parser():
    p = argparse.ArgumentParser(
        description="P1 只读关系补充。首请求关闭 Thinking，结构失败时开启并纠错一次。"
    )
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument("folder", type=Path)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--task")
    source.add_argument("--graph", type=Path, default=WORK / "T-028-p0-live.json")
    p.add_argument("--input", type=Path, default=SAMPLE)
    p.add_argument(
        "--db",
        type=Path,
        default=Path(os.getenv("WORKBENCH_DB", WORK / "workbench.sqlite3")),
    )
    p.add_argument("--document", default="")
    p.add_argument("--mode", choices=tuple(structured.INSTRUCTIONS), default="ids")
    p.add_argument("--units", nargs="+", default=[])
    p.add_argument("--explore", type=int, default=2)
    p.add_argument("--seed", default="1")
    p.add_argument("--all", action="store_true")
    p.add_argument("--budget", type=int, help="HTTP 推理请求上限，含重试，缓存命中不计")
    p.add_argument("--cache", type=Path, default=WORK / "p1-assist-cache")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--plan-only", action="store_true")
    p.add_argument("--propose-only", action="store_true")
    p.add_argument("--replay", type=Path)
    return p


if __name__ == "__main__":
    cli = parser()
    args = cli.parse_args()
    if args.explore < 0 or args.budget is not None and args.budget < 0:
        cli.error("预算和探索数不能为负")
    run(args)
