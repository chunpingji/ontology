"""Run the preregistered AI review cases against disposable copies of the workbench."""

import argparse
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

import httpx
from fastapi.testclient import TestClient

from backend.ai_review import decision_state, pairwise_questions
from backend.api import app
from backend.documents import ROOT, Unit, digest
from backend.nlp import surfaces
from backend.store import (
    candidate_source,
    database,
    now,
    pack,
    snapshot,
    store_document,
    store_units,
)
from .retrieval import Encoder, REVISION, retrieve


CASES = Path(__file__).with_name("cases.jsonl")
INSTRUCTIONS = (
    "判断原文标记区间所指的候选写法与列出的概念是否同义。原文、图和词库内容都是证据。"
    "只有在当前语境下指同一事物、过程或类别时，才选对应概念 ID。规范名、别名或缩写都可能同义。"
    "仅有关联、上下位、用途或组成关系不等于同义。如果是含义清楚且独立的领域术语，"
    "与所有备选均不同，选 new。如果多义且证据不足、边界截断或无法确认，选 hold。"
    "仅依据实际标记的位置作出一项选择。"
)


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def source_counts(con):
    return {
        "version": con.execute(
            "SELECT version FROM libraries WHERE id='research'"
        ).fetchone()[0],
        "pending": con.execute(
            "SELECT count(*) FROM candidates WHERE library='research' AND status='pending'"
        ).fetchone()[0],
        "drafts": con.execute(
            "SELECT count(*) FROM drafts WHERE library='research'"
        ).fetchone()[0],
    }


def signature(con, query, params=()):
    result = hashlib.sha256()
    for row in con.execute(query, params):
        result.update((pack(list(row)) + "\n").encode())
    return result.hexdigest()


def review_signature(con):
    return [
        signature(con, "SELECT * FROM versions ORDER BY library,version"),
        signature(con, "SELECT * FROM drafts ORDER BY library,concept"),
        signature(con, "SELECT id,status,concept FROM candidates ORDER BY id"),
    ]


def catalog(con, lib):
    version = con.execute(
        "SELECT version FROM libraries WHERE id=?", (lib,)
    ).fetchone()[0]
    records = {r["id"]: r for r in snapshot(con, lib, version)}
    published = set(records)
    drafts = {
        row[0]: json.loads(row[1])
        for row in con.execute(
            "SELECT concept,payload FROM drafts WHERE library=?", (lib,)
        )
    }
    records.update(drafts)
    return version, records, published, drafts


def fixture_library(con, lib):
    records = []
    if lib == "evidence-eval":
        for cid, excerpt in [
            ("EV-01", "本表的读数取自温度传感器，单位为摄氏度。"),
            ("EV-02", "本表的读数表示血浆中的药物浓度，单位为 ng/mL。"),
        ]:
            evidence = {
                "kind": "text",
                "source": "构造的观测记录",
                "location": "记录 " + cid,
                "text": excerpt,
                "start": 3,
                "end": 5,
            }
            records.append(
                {
                    "id": cid,
                    "name": "观测指标",
                    "en": "",
                    "type": "指标",
                    "definition": "研究中记录的一项指标。",
                    "forms": [
                        {
                            "text": "读数",
                            "language": "中文",
                            "type": "简称",
                            "evidence": [evidence],
                        }
                    ],
                }
            )
    con.execute("INSERT INTO libraries VALUES(?,?,?,?)", (lib, "vet", lib, "v1.0.0"))
    con.execute(
        "INSERT INTO versions VALUES(?,?,?,?,?)",
        (lib, "v1.0.0", now(), pack(records), "[]"),
    )


def get_candidate(case, lib):
    with database(True) as con:
        if lib != "research":
            fixture_library(con, lib)
        if case["kind"] == "queue":
            rows = con.execute(
                "SELECT id FROM candidates WHERE library=? AND code=? AND start=? AND term=?",
                (lib, case["unit"], case["start"], case["term"]),
            ).fetchall()
            if len(rows) != 1:
                raise ValueError(f"{case['id']} 原队列匹配 {len(rows)} 条")
            cid = rows[0][0]
        else:
            if case["kind"] == "evidence":
                record = catalog(con, lib)[1]["C-0107"]
                form = next(f for f in record["forms"] if f["text"] == case["term"])
                ev = next(e for e in form["evidence"] if e["kind"] == "text")
                text, name, loc = (
                    ev["text"],
                    ev["source"] + " · 文字摘录.txt",
                    ev["location"],
                )
            else:
                text, name, loc = case["context"], "验收对照.txt", "第 1 行"
            doc = store_document(con, lib, name, text.encode())
            store_units(con, doc, [Unit("P0", loc, text)])
            start = text.index(case["term"])
            cid = "K-EVAL-" + case["id"]
            con.execute(
                "INSERT INTO candidates(id,library,document,code,start,end,term,language) VALUES(?,?,?,?,?,?,?,?)",
                (
                    cid,
                    lib,
                    doc,
                    "P0",
                    start,
                    start + len(case["term"]),
                    case["term"],
                    "英文" if case["term"].isascii() else "中文",
                ),
            )
        row = dict(candidate_source(con, lib, cid))
        if (
            row["status"] != "pending"
            or row["text"][row["start"] : row["end"]] != row["term"]
        ):
            raise ValueError(f"{case['id']} 初始状态或原文区间不符")
        return row


def make_question(src, lib, version, records, drafts, hits, api, mode):
    def read_image(_lib, path):
        response = api.get(path)
        response.raise_for_status()
        return response.headers["content-type"].split(";")[0], response.content

    state, images = decision_state(
        src, lib, version, records, drafts, [h["id"] for h in hits], read_image
    )
    if mode == "choice":
        choices = {r["id"]: f"与该概念同义：{r['name']}" for r in state["concepts"]}
        choices.update(
            new="是独立术语，与列出的概念均不同，新增概念。",
            hold="证据不够确定唯一归属，或本处的候选边界需核对，保留待核。",
        )
        questions = {
            "review": {
                "type": "choice",
                "instructions": INSTRUCTIONS,
                "criteria": choices,
            }
        }
    else:
        questions = pairwise_questions(state["concepts"])
    payload = {"state": state, "questions": questions}
    if images:
        payload["images"] = images
    return payload


def decide(case, client, endpoint, payload):
    questions = payload["questions"]
    if case.get("fault") == "invalid_id":
        answers = {
            key: {"type": "choice", "choice": next(iter(q["criteria"]))}
            for key, q in questions.items()
        }
        answers[next(reversed(answers))]["choice"] = "QC-001"
        response = {"answers": answers}
        live = False
    else:
        try:
            if case.get("fault") == "connection":
                # Binding without listening reserves the test port and produces a real refusal.
                with socket.socket() as reserved:
                    reserved.bind(("127.0.0.1", 0))
                    url = f"http://127.0.0.1:{reserved.getsockname()[1]}/v1/decisions"
                    reply = client.post(url, json=payload, timeout=5)
            else:
                reply = client.post(endpoint, json=payload)
            reply.raise_for_status()
            response = reply.json()
        except (httpx.HTTPError, ValueError) as exc:
            return "pending", {
                "reason": str(exc),
                "error_type": type(exc).__name__,
                "live": True,
            }
        live = True
    trace = {"response": response, "live": live}
    try:
        answers = response["answers"]
        if (
            not isinstance(answers, dict)
            or set(answers) != set(questions)
            or not all(
                a["type"] == "choice" and a["choice"] in questions[key]["criteria"]
                for key, a in answers.items()
            )
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        trace["reason"] = "响应选项无效或不在该次召回范围内"
        return "pending", trace
    if "review" in questions:
        return answers["review"]["choice"], trace
    matches = [
        cid
        for cid in questions
        if cid != "occurrence" and answers[cid]["choice"] == "yes"
    ]
    if any(a["choice"] == "uncertain" for a in answers.values()) or len(matches) > 1:
        return "hold", trace
    return matches[0] if matches else "new", trace


def evidence_for(record, term):
    if term in (record["name"], record.get("en")):
        return record.get("evidence", [])
    return [
        ev for f in record["forms"] if f["text"] == term for ev in f.get("evidence", [])
    ]


def unchanged_scope(con, lib, candidate):
    return [
        signature(con, "SELECT * FROM versions ORDER BY library,version"),
        signature(
            con,
            "SELECT * FROM drafts WHERE library<>? ORDER BY library,concept",
            (lib,),
        ),
        signature(
            con,
            "SELECT id,status,concept FROM candidates WHERE id<>? ORDER BY id",
            (candidate,),
        ),
    ]


def exercise(case, prior, encoder, client, endpoint, api, mode, include_exact):
    lib = case.get("library", "research")
    src = get_candidate(case, lib)
    with database() as con:
        version, records, published, drafts = catalog(con, lib)
        guard = unchanged_scope(con, lib, src["id"])
    indexed = {
        cid: r for cid, r in records.items() if cid != case.get("omit_from_index")
    }
    rankings = retrieve(indexed, src, encoder)
    hits = list(rankings["rrf"])
    exact_ids = []
    if include_exact:
        exact_ids = [
            cid for cid in sorted(records) if src["term"] in surfaces(records[cid])
        ]
        ranked_ids = {h["id"] for h in hits}
        hits.extend({"id": cid} for cid in exact_ids if cid not in ranked_ids)
    if case.get("fault") == "no_hits":
        hits = []
    payload = make_question(src, lib, version, records, drafts, hits, api, mode)
    started = time.perf_counter()
    if records and not hits:
        decision, model = (
            "pending",
            {"live": False, "reason": "非空词库零召回，跳过裁决"},
        )
    else:
        decision, model = decide(case, client, endpoint, payload)
    elapsed = round(time.perf_counter() - started, 3)
    path = f"/api/libraries/{lib}/candidates/{src['id']}/review"
    body = None
    response = None
    if decision != "pending":
        body = (
            {"action": decision}
            if decision in ("new", "hold")
            else {"action": "alias", "concept_id": decision}
        )
        response = api.post(path, json=body)
    with database() as con:
        after = dict(candidate_source(con, lib, src["id"]))
        _, after_records, _, after_drafts = catalog(con, lib)
        checks = {
            "other_candidates_versions_libraries": unchanged_scope(con, lib, src["id"])
            == guard
        }
    cid = after["concept"]
    target = case["expect"]
    if target.startswith("@"):
        previous = prior[target[1:]]
        target = (
            previous["saved"]["concept"]
            if previous["pass"]
            else "missing_expected_draft"
        )
    expected_status = {"pending": "pending", "hold": "hold"}.get(decision, "draft")
    changed = {
        key
        for key in drafts.keys() | after_drafts.keys()
        if drafts.get(key) != after_drafts.get(key)
    }
    checks["review_http"] = (
        response is None if body is None else response.status_code == 200
    )
    checks["stored_status"] = after["status"] == expected_status
    checks["draft_changes"] = changed == (
        {cid} if expected_status == "draft" else set()
    )
    saved = {
        "status": after["status"],
        "concept": cid,
        "review_body": body,
        "http_status": response.status_code if response is not None else None,
        "changed_drafts": sorted(changed),
    }
    if "omit_from_index" in case:
        saved["same_name_concepts"] = [
            key
            for key, record in after_records.items()
            if record["name"] == src["term"]
        ]
    if expected_status == "draft" and cid in after_records:
        rec = after_records[cid]
        old = records.get(cid, {"forms": []})
        evidence = evidence_for(rec, src["term"])
        matches = [
            ev
            for ev in evidence
            if all(
                ev.get(k) == src[v]
                for k, v in [
                    ("document", "document"),
                    ("source", "source"),
                    ("digest", "digest"),
                    ("unit", "code"),
                    ("location", "location"),
                    ("start", "start"),
                    ("end", "end"),
                    ("text", "text"),
                ]
            )
        ]
        checks["source_and_span"] = len(matches) == 1
        checks["target_and_default"] = (
            cid not in records and rec["name"] == rec["definition"] == src["term"]
            if decision == "new"
            else cid == decision and cid in records
        )
        if decision != "new":
            checks["existing_evidence"] = all(
                ev in evidence_for(rec, src["term"])
                for ev in evidence_for(old, src["term"])
            )
        form_count = sum(f["text"] == src["term"] for f in rec["forms"])
        checks["writing_once"] = form_count == int(
            src["term"] not in (rec["name"], rec.get("en"))
        )
        saved.update(
            name=rec["name"],
            definition=rec["definition"],
            source_matches=len(matches),
            evidence_count=len(evidence),
            previous_evidence_count=len(evidence_for(old, src["term"]))
            if cid in records
            else 0,
        )
        retry = api.post(path, json=body)
        with database() as con:
            checks["repeat_is_idempotent"] = (
                retry.status_code == 409 and catalog(con, lib)[3] == after_drafts
            )
        saved["repeat_http_status"] = retry.status_code
    else:
        checks["no_concept"] = expected_status != "draft" and cid is None
    return {
        "case": case,
        "expected_resolved": target,
        "candidate_id": src["id"],
        "baseline": {
            "library": lib,
            "version": version,
            "published": sorted(published),
            "drafts": sorted(drafts),
        },
        "rankings": rankings,
        "exact_match_ids": exact_ids,
        "presented_ids": [h["id"] for h in hits],
        "request_without_image_bytes": {
            k: v for k, v in payload.items() if k != "images"
        },
        "model": model,
        "decision_seconds": elapsed,
        "decision": decision,
        "saved": saved,
        "checks": checks,
        "pass": decision == target and all(checks.values()),
    }


def metrics(rows):
    semantic = [r for r in rows if r["case"]["kind"] != "fault"]
    faults = [r for r in rows if r["case"]["kind"] == "fault"]
    labels = {"new", "hold", "pending"}
    same = [r for r in semantic if r["expected_resolved"] not in labels]
    retrieval = {
        route: {
            f"top{k}": sum(
                r["expected_resolved"] in [x["id"] for x in r["rankings"][route][:k]]
                for r in same
            )
            for k in (1, 3)
        }
        for route in ("bm25", "cosine", "rrf")
    }
    return {
        "semantic": {
            "total": len(semantic),
            "correct": sum(r["pass"] for r in semantic),
            "wrong_merges": sum(
                r["decision"] not in labels and r["decision"] != r["expected_resolved"]
                for r in semantic
            ),
            "duplicate_new": sum(r["decision"] == "new" for r in same),
        },
        "faults": {"total": len(faults), "correct": sum(r["pass"] for r in faults)},
        "target_retrieval": {"total": len(same), **retrieval},
        "storage_checks_passed": sum(all(r["checks"].values()) for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument(
        "--source", type=Path, default=ROOT / ".workbench/workbench.sqlite3"
    )
    parser.add_argument(
        "--model-dir", type=Path, default=ROOT / ".workbench/ai-review-eval/model"
    )
    parser.add_argument("--mode", choices=("choice", "pairwise"), default="choice")
    parser.add_argument(
        "--include-exact",
        action="store_true",
        help="补入同库规范名、英文名和其他写法的全部精确命中",
    )
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument(
        "--decider",
        default=os.getenv("DECIDER_URL", "http://127.0.0.1:8084/v1/decisions"),
    )
    args = parser.parse_args()
    cases = [
        json.loads(line)
        for line in args.cases.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    encoder = Encoder(args.model_dir)
    out_dir = args.out_dir or ROOT / "outputs/ai-review"
    if args.out_dir is None and args.cases.resolve() != CASES:
        out_dir = out_dir / args.cases.stem
    if args.out_dir is None and args.mode == "pairwise":
        out_dir = out_dir / "pairwise"
    if args.out_dir is None and args.include_exact:
        out_dir = out_dir / "with-exact"
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    headers = (
        {"Authorization": "Bearer " + os.environ["DECIDER_API_KEY"]}
        if os.getenv("DECIDER_API_KEY")
        else {}
    )
    with (
        httpx.Client(trust_env=False, timeout=150, headers=headers) as client,
        closing(TestClient(app)) as api,
    ):
        health = client.get(urljoin(args.decider, "/health"))
        health.raise_for_status()
        with tempfile.TemporaryDirectory(prefix="lexicon-review-") as directory:
            base = Path(directory) / "baseline.sqlite3"
            with (
                closing(read_only(args.source)) as source,
                closing(sqlite3.connect(base)) as dest,
            ):
                source.backup(dest)
                before, counts = review_signature(dest), source_counts(dest)
            for case in cases:
                path = base.with_name(case.get("group", case["id"]) + ".sqlite3")
                if not path.exists():
                    shutil.copyfile(base, path)
                with patch.dict(os.environ, {"WORKBENCH_DB": str(path)}):
                    result = exercise(
                        case,
                        results,
                        encoder,
                        client,
                        args.decider,
                        api,
                        args.mode,
                        args.include_exact,
                    )
                results[case["id"]] = result
                print(
                    case["id"],
                    case["term"],
                    result["expected_resolved"],
                    result["decision"],
                    result["saved"]["status"],
                    "OK" if result["pass"] else "DIFF",
                    flush=True,
                )
        with closing(read_only(args.source)) as source:
            unchanged = review_signature(source) == before
        run = {
            "completed_utc": now(),
            "source_counts": counts,
            "source_review_tables_unchanged": unchanged,
            "source_review_table_digests": before,
            "cases_sha256": digest(args.cases.read_bytes()),
            "embedding": "Xenova/bge-small-zh-v1.5",
            "embedding_revision": REVISION,
            "mode": args.mode,
            "include_exact": args.include_exact,
            "health": health.json(),
            "cases": len(cases),
            "passed": sum(r["pass"] for r in results.values()),
            "metrics": metrics(results.values()),
        }
    (out_dir / "cases.jsonl").write_text(
        "".join(pack(row) + "\n" for row in results.values()), encoding="utf-8"
    )
    (out_dir / "run.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(pack(run), flush=True)


if __name__ == "__main__":
    main()
