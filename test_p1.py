"""P1 regression tests use a local in-memory transport. No workbench or GPU required."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

from backend.documents import SAMPLE, Unit, read_units
from evaluate_relations import EXAMPLES, read_jsonl, score
from experiments.p1 import ground, judge, metrics, propose, report, telemetry


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.units = [Unit("P1", "S", "方法。甲不包含乙。")]
        self.segs = propose.segments("doc", self.units)
        self.row = ["P1_3", "甲", "包含", "乙", "否定", "陈述", [], ""]
        self.graph = {
            "mentions": [],
            "relations": [],
            "relation_candidates": [],
            "evidence": {},
        }

    def test_offset_and_occurrence(self):
        item = ground.ground(self.row, self.segs)
        self.assertEqual(
            (item["subject"]["start"], item["predicate_start"], item["object"]["end"]),
            (3, 5, 8),
        )
        seg = {"text": "甲属于甲组", "offset": 10}
        self.assertEqual(ground.locate(["甲", 2], seg)["start"], 13)
        for value in ("甲", ["甲", 3], ["甲", True], "丙", ""):
            with self.assertRaises(ValueError):
                ground.locate(value, seg)

    def test_schema_scope_and_marks(self):
        for i, v in [
            (0, "T6R7C2"),
            (1, "方法"),
            (1, ""),
            (2, "乙"),
            (4, "是"),
            (6, ["丙"]),
            (7, "方法"),
        ]:
            row = self.row.copy()
            row[i] = v
            with self.assertRaises(ValueError):
                ground.ground(row, self.segs)
        with self.assertRaisesRegex(ValueError, "symbol"):
            ground.ground(
                ["P1", "5", "拟开发产品", "√", "肯定", "陈述", [], ""],
                {"P1": {"text": "5 拟开发产品 √", "unit": "P1", "offset": 0}},
            )

    def test_no_upgrading_pending_or_conflicting(self):
        c = ground.ground(self.row, self.segs)
        old = dict(c, status="pending", id="r0", subject=None)
        self.assertEqual(ground.compare(c, [old]), ("pending", "r0"))
        old.update(subject=c["subject"], status="accepted")
        self.assertEqual(ground.compare(c, [old])[0], "covered")
        for other in (
            dict(c, polarity="肯定"),
            dict(c, subject=c["object"], object=c["subject"]),
        ):
            self.assertEqual(ground.compare(other, [old])[0], "conflict")

    def test_guards_and_document_scoped_deduplication(self):
        batch = {
            "keys": list(self.segs),
            "rows": [self.row, self.row, None],
            "batch": 1,
        }
        docs = {"a": self.graph, "b": self.graph}
        rows = ground.process(
            [dict(batch, source=s) for s in docs], docs, {s: self.segs for s in docs}
        )
        self.assertEqual(
            [r["kind"] for r in rows], ["novel", "duplicate", "invalid"] * 2
        )
        self.assertEqual(
            ground.guard(dict(rows[0], polarity="肯定"), self.segs["P1_3"]), "negation"
        )
        self.assertEqual(
            ground.guard(dict(rows[0], modality="条件"), self.segs["P1_3"]), "condition"
        )

    def test_scoring_never_mutates_original(self):
        c = dict(
            ground.ground(self.row, self.segs),
            kind="novel",
            decision="accept",
            guard=None,
            id="r",
        )
        baseline = deepcopy(self.graph)
        simulated = report.simulate(self.graph, self.units, [c], "combined")
        facts = [["甲", "包含", "乙", {"polarity": "否定"}]]
        labels = [{"unit": "P1", "excerpt": "甲不包含乙", "facts": facts}]
        self.assertEqual(score(simulated, self.units, labels)["recall"], "1/1")
        self.assertEqual(baseline, self.graph)
        for change in ({"decision": "review"}, {"kind": "pending"}, {"guard": "scope"}):
            self.assertFalse(report.includes(dict(c, **change), "combined"))

    def test_added_annotations_and_prose_selection(self):
        units = read_units(SAMPLE.name, SAMPLE.read_bytes())
        labels = read_jsonl(EXAMPLES / "relations-p1.jsonl")
        results = score(self.graph, units, labels)
        self.assertEqual(results["candidate_recall"], "0/16")
        self.assertEqual(results["recall"], "0/14")
        segments = propose.segments("sample", units)
        self.assertTrue(all(15 <= int(s["unit"][1:]) < 154 for s in segments.values()))
        chosen = list(propose.jobs({"sample": segments}, "prose"))
        self.assertEqual(len(chosen), 63)
        self.assertTrue(
            all(
                next(iter(batch.values())).strip().endswith("。")
                for _, _, batch in chosen
            )
        )


class ContractTests(unittest.TestCase):
    def test_only_loopback(self):
        for url in (
            "http://not-local.invalid",
            "https://127.0.0.1@not-local.invalid",
            "file:///tmp/test",
        ):
            with self.assertRaises(ValueError):
                telemetry.local_origin(url)
        self.assertEqual(
            telemetry.local_origin("http://127.0.0.1:8082/v1"), "http://127.0.0.1:8082"
        )

    def recorded(self, handler, action):
        with (
            tempfile.TemporaryDirectory() as tmp,
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            patch.dict(
                "os.environ",
                {
                    "QWEN4_BASE_URL": "http://127.0.0.1/v1",
                    "DECIDER_URL": "http://127.0.0.1/v1/decisions",
                    "DECIDER_PROTOCOL": "native",
                    "QWEN4_API_KEY": "private-test-value",
                },
            ),
        ):
            recorder = telemetry.Recorder(client, Path(tmp), perf_counter())
            reply = action(recorder)
            logs = read_jsonl(Path(tmp) / "requests.jsonl")
            self.assertNotIn("private-test-value", str(logs))
            return reply, logs

    def test_retry_empty_and_usage(self):
        attempts = []

        def handle(request):
            attempts.append(json.loads(request.content))
            content = "invalid" if len(attempts) == 1 else '{"rows":[]}'
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 4},
                },
            )

        rows, logs = self.recorded(
            handle, lambda rec: propose.query(rec, "s", 0, {"P1": "原句"}, "sentence")
        )
        self.assertEqual(rows, [])
        self.assertEqual(json.loads(attempts[0]["messages"][1]["content"]), "原句")
        data = metrics.performance(logs)
        self.assertEqual(
            [
                data[k]
                for k in (
                    "calls",
                    "attempts",
                    "retries",
                    "empty",
                    "failures",
                    "in_tokens",
                    "chars",
                )
            ],
            [1, 2, 1, 1, 0, 20, 2],
        )
        self.assertEqual(data["p95"], max(r["seconds"] for r in logs))
        self.assertIsNone(
            metrics.performance([dict(r, usage=None) for r in logs])["in_tokens"]
        )

    def test_no_labels_in_decider_and_invalid_reply_fails_closed(self):
        def handle(request):
            state = json.loads(request.content)["state"]
            self.assertEqual(state, {"原文": "原句", "候选": {"谓词": "含有"}})
            return httpx.Response(200, json={"answers": {"r": {"choice": "accept"}}})

        result, logs = self.recorded(
            handle,
            lambda rec: judge.decision(
                rec, "decider", "doc", "r0", "原句", {"谓词": "含有"}, True
            ),
        )
        self.assertEqual(result, {"choice": "review", "unavailable": True})
        self.assertEqual(metrics.performance(logs)["failures"], 1)

    def test_split_any_negative_and_uncertainty(self):
        for vote, expected in [
            ("no", "reject"),
            ("unknown", "review"),
            ("yes", "accept"),
        ]:

            def handle(request, vote=vote):
                answers = {k: {"choice": "yes"} for k in judge.CHECKS}
                answers["scope"]["choice"] = vote
                return httpx.Response(
                    200,
                    json={
                        "answers": answers,
                        "usage": {"input_tokens": 38, "output_tokens": 0},
                    },
                )

            result, logs = self.recorded(
                handle,
                lambda rec: judge.decision(
                    rec, "decider", "doc", "r0", "原句", {}, True
                ),
            )
            self.assertEqual(result["choice"], expected)
            self.assertEqual(metrics.performance(logs)["out_tokens"], 0)
