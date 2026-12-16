"""P1.1–1.3 contracts, independent of model services and workbench data."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

from backend import models
from backend.documents import Unit
from evaluate_relations import read_jsonl
from experiments.p1 import (
    assist,
    assist_report,
    reconcile,
    review,
    selection,
    structured,
    telemetry,
)

SEG = {
    "text": "甲包含乙。",
    "offset": 8,
    "unit": "P1",
    "key": "P1_8",
    "document": "d",
    "corpus_version": "cv",
    "mentions": [],
    "prior": [],
}
TABLE = {
    "t1": {"text": "甲", "start": 8, "end": 9, "roles": "a"},
    "t2": {"text": "包含", "start": 9, "end": 11, "roles": "p"},
    "t3": {"text": "乙", "start": 11, "end": 12, "roles": "a"},
}
ROW = {
    "subject": "t1",
    "predicate": "t2",
    "object": "t3",
    "modality": "陈述",
    "polarity": "肯定",
    "qualifiers": [],
    "conditions": [],
}
REPLY = {"relations": [ROW], "needs_discovery": False}


def aligned(seg=SEG, s="甲", p="包含", o="乙", **options):
    data = dict(ROW, subject=s, predicate=p, object=o, **options)
    return dict(structured.align(data, seg, {}, "surface"), method="surface", id="r")


def accepted(c, **changes):
    result = dict(c, status="accepted", sources=["P0"], id="p0")
    result.update(changes)
    return result


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.g = {
            "documents": {"d": {"corpus_version": "cv"}},
            "relation_candidates": [],
            "mentions": [],
        }

    def select(self, *texts, **options):
        units = [Unit(f"P{i}", "", t) for i, t in enumerate(texts)] + [
            Unit("T1R1C2", "", "甲包含乙。")
        ]
        return selection.plan(self.g, units, "d", **options)

    def test_filter_manual_and_exploration(self):
        for text in (
            "5 拟开发产品 √",
            " √ ×",
            "3.2 项目介绍",
            "表3-4 产品",
            "因此，我司计划开发的给药周期目标为。",
            "成分包括…",
            "电话：010",
        ):
            self.assertTrue(self.select(text, all_sentences=True)[0]["skip"], text)
        segs = self.select("甲包含乙。乙具有丙。", "乙包括丙。", "乙含丁。")
        self.assertEqual(len(segs), 4)
        self.assertEqual(
            segs, self.select("甲包含乙。乙具有丙。", "乙包括丙。", "乙含丁。")
        )
        self.assertEqual(sum(s["reasons"] == ["explore"] for s in segs), 2)
        selected = self.select("甲包含乙。乙具有丙。", selected=["P0_5"])
        self.assertEqual([r["skip"] for r in selected], ["out_of_scope", ""])
        self.assertEqual(selected[1]["offset"], 5)
        with self.assertRaises(ValueError):
            self.select("甲包含乙。", selected=["P2"])

    def test_gap_pending_and_parallel(self):
        gap = {
            "predicate_start": 1,
            "predicate_end": 3,
            "status": "excluded",
            "stage": "subject_phrase",
            "unit": "P0",
            "evidence": "d/P0",
        }
        self.g["relation_candidates"] = [gap]
        self.assertEqual(self.select("甲包含乙。")[0]["reasons"], ["subject_phrase"])
        prior = dict(gap, status="pending", object=None)
        self.g["relation_candidates"].append(prior)
        self.assertEqual(self.select("甲包含乙。")[0]["skip"], "covered")
        prior.update(status="accepted", object={"start": 3, "end": 4})
        self.assertEqual(
            self.select("甲包含乙、丙。")[0]["reasons"], ["incomplete_list"]
        )
        self.g["relation_candidates"].append(dict(prior, object={"start": 5, "end": 6}))
        self.assertTrue(self.select("甲包含乙、丙。")[0]["skip"])
        self.assertEqual(
            self.select("甲包含乙。", "如果温度升高，压力会上升。")[1]["reasons"],
            ["scope"],
        )


class StructuredTests(unittest.TestCase):
    def test_closed_schema_and_role_constraints(self):
        payload = structured.payload(SEG, TABLE, "ids", "model")
        fmt = payload["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertTrue(fmt["json_schema"]["strict"])
        spec = fmt["json_schema"]["schema"]
        for obj in (spec, spec["properties"]["relations"]["items"]):
            self.assertEqual(set(obj["required"]), set(obj["properties"]))
            self.assertFalse(obj["additionalProperties"])
        self.assertTrue(structured.validate(REPLY, spec))
        self.assertFalse(structured.validate(dict(REPLY, needs_discovery=1), spec))
        for r in (
            dict(ROW, extra="x"),
            dict(ROW, predicate="t3"),
            dict(ROW, object="t99"),
            dict(ROW, subject="t2"),
            dict(ROW, qualifiers=["x"]),
            dict(ROW, polarity="未知"),
            {},
        ):
            self.assertFalse(structured.validate(dict(REPLY, relations=[r]), spec))
        self.assertNotIn("P1_8", str(payload))
        self.assertFalse(structured.usable({"t2": TABLE["t2"]}))

    def test_coordinates_ambiguity_and_open_context(self):
        item = structured.align(ROW, SEG, TABLE, "ids")
        self.assertEqual(reconcile.core(item), ((8, 9), (9, 11), (11, 12)))
        seg = dict(SEG, text="甲含乙，甲含丙。")
        ref = {"text": "甲", "left": "，", "right": "含"}
        self.assertEqual(structured.reference(ref, seg, {}, "open")["start"], 12)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            structured.reference(dict(ref, left=""), seg, {}, "open")
        with self.assertRaisesRegex(ValueError, "not_in_source"):
            structured.reference(dict(ref, right="是"), seg, {}, "open")
        with self.assertRaisesRegex(ValueError, "overlap"):
            structured.align(dict(ROW, object="t1"), SEG, TABLE, "ids")
        with self.assertRaisesRegex(ValueError, "not_in_source"):
            structured.align(ROW, dict(SEG, text="甲包含丁。"), TABLE, "ids")
        with self.assertRaisesRegex(ValueError, "symbol"):
            aligned(dict(SEG, text="5 拟开发产品 √"), "5", "拟开发产品", "√")

    def test_all_qualifiers_must_be_local_and_grounded(self):
        with self.assertRaisesRegex(ValueError, "not_in_source"):
            aligned(qualifiers=["昨日"])
        seg = dict(SEG, text="若降雨，甲可能包含乙。")
        c = aligned(
            seg, modality="条件", qualifiers=["可能", "可能"], conditions=["若降雨"]
        )
        self.assertEqual(len(c["qualifiers"]), 1)
        self.assertEqual(c["condition"]["start"], 8)
        self.assertIsNone(reconcile.local_problem(c, seg))
        self.assertEqual(
            reconcile.local_problem(dict(c, qualifiers=[]), seg), "missing_qualifier"
        )


class ReconciliationTests(unittest.TestCase):
    def test_exact_provenance_protect_pending_and_conflicts(self):
        c = aligned()
        orig = accepted(c)
        seg = dict(SEG, prior=[orig])
        before = deepcopy(seg)
        self.assertEqual(reconcile.reconcile(seg, [c])[0]["kind"], "duplicate")
        self.assertEqual(c["sources"], ["P0", "surface"])
        self.assertEqual(seg, before)
        self.assertEqual(
            reconcile.compare(c, dict(orig, status="pending", subject=None))[0],
            "pending",
        )
        for changed in (
            dict(orig, object=c["subject"], subject=c["object"]),
            dict(orig, polarity="否定"),
            dict(orig, modality="计划"),
            dict(orig, condition={"start": 0, "end": 4}),
            dict(orig, qualifiers=[{"text": "至少10", "start": 2, "end": 6}]),
        ):
            self.assertEqual(reconcile.compare(c, changed)[0], "conflict")
        for changed in (
            dict(orig, corpus_version="cv2"),
            dict(orig, evidence="d/P2"),
            dict(orig, evidence="e/P1"),
            dict(orig, predicate_start=20, predicate_end=22),
        ):
            self.assertIsNone(reconcile.compare(c, changed))

    def test_boundary_movement_and_possible_duplicate(self):
        seg = dict(SEG, text="主要产品包括乙。")
        old = aligned(seg, "产品", "包括", qualifiers=["主要"])
        self.assertEqual(
            reconcile.compare(aligned(seg, "主要产品", "包括"), old),
            ("covered", "modifier_boundary"),
        )
        self.assertEqual(
            reconcile.compare(aligned(seg, "产品", "包括"), old)[0],
            "possible_duplicate",
        )
        seg = dict(SEG, text="甲的主要病原包括乙。")
        old = aligned(seg, "甲", "主要病原包括")
        other = aligned(seg, "病原", "包括")
        self.assertEqual(
            reconcile.compare(other, old), ("covered", "role_inside_predicate")
        )
        self.assertEqual(
            reconcile.compare(dict(other, modality="计划"), old)[0], "conflict"
        )

    def test_model_agreement_conflicts_and_different_locations(self):
        a = aligned()
        b = dict(a, id="r2", method="open")
        reconcile.reconcile(SEG, [a, b])
        self.assertEqual((a["kind"], b["kind"]), ("novel", "duplicate"))
        self.assertEqual(a["sources"], ["surface", "open"])
        a = aligned()
        b = dict(a, id="r2", polarity="否定")
        reconcile.reconcile(SEG, [a, b])
        self.assertEqual([a["kind"], b["kind"]], ["conflict", "conflict"])
        self.assertIsNone(reconcile.compare(a, aligned(dict(SEG, offset=20))))

    def test_local_protections(self):
        for text, opts, expected in (
            ("甲不包含乙。", {}, "negation"),
            ("甲计划包含乙。", {}, "plan"),
            ("如果下雨，甲包含乙。", {}, "missing_condition"),
            (
                "温度超过10，甲包含乙。",
                {"conditions": ["温度超过10"], "modality": "条件"},
                "threshold",
            ),
            ("本品包含乙。", {"s": "本品"}, "unresolved"),
            ("甲包含乙。", {"modality": "测量"}, "scope"),
            ("甲包含乙。", {"modality": "条件"}, "condition"),
            ("也可以包含乙。", {"s": "也可以"}, "adverbial_subject"),
            ("其中包含乙。", {"s": "其中"}, "adverbial_subject"),
            ("乙是甲。", {"p": "是"}, "copula_direction"),
            (
                "临床上通常需要联合用药。",
                {"s": "临床上通常", "p": "需要", "o": "联合用药"},
                "adverbial_subject",
            ),
            (
                "本次进行对比研究。",
                {"s": "本次", "p": "进行", "o": "对比研究"},
                "adverbial_subject",
            ),
            (
                "甲不存在乙、丙等问题。",
                {"p": "存在", "polarity": "否定"},
                "negation_scope",
            ),
            ("甲接触乙，随后引起反应。", {"p": "引起", "o": "反应"}, "causal_chain"),
            ("甲包含风险比。", {"o": "风险"}, "truncated_object"),
            ("甲的数量递增。", {"p": "递增", "o": "数量"}, "intransitive"),
        ):
            seg = dict(SEG, text=text)
            c = aligned(seg, **opts)
            reconcile.reconcile(seg, [c])
            self.assertEqual((c["kind"], c["reason"]), ("guarded", expected))


def completion(data=REPLY, finish="stop", refusal=None):
    content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"content": content, "refusal": refusal},
                    "finish_reason": finish,
                }
            ]
        },
    )


def votes():
    return httpx.Response(
        200, json={"answers": {k: {"choice": "yes"} for k in assist.CHECKS}}
    )


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.sent = []
        self.responses = []

        def handle(request):
            self.sent.append(json.loads(request.content))
            return self.responses.pop(0)

        client = httpx.Client(transport=httpx.MockTransport(handle))
        self.addCleanup(client.close)
        env = patch.dict(
            "os.environ",
            {
                "QWEN4_BASE_URL": "http://127.0.0.1/v1",
                "DECIDER_URL": "http://localhost/v1/decisions",
                "DECIDER_PROTOCOL": "native",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.rec = telemetry.Recorder(client, self.path, perf_counter())
        self.calls = assist.Calls(self.rec, models.model_config(), self.path / "cache")

    def ask(self):
        return self.calls.qwen(SEG, TABLE, "ids")

    def thinking_flags(self):
        return [
            body["chat_template_kwargs"]["enable_thinking"]
            for body in self.sent
            if "messages" in body
        ]

    def test_retry_refusal_truncation_and_schema(self):
        for reason, malformed in (
            ("incomplete", completion(finish="length")),
            ("schema", completion(dict(REPLY, relations=[{}]))),
            ("duplicate_key", completion('{"relations":[],"relations":[]}')),
            ("invalid_json", completion("{")),
            ("missing_content", httpx.Response(200, json={"choices": []})),
            (
                "missing_content",
                httpx.Response(
                    200, json={"choices": [{"message": {}, "finish_reason": "stop"}]}
                ),
            ),
        ):
            self.responses = [malformed, completion()]
            self.calls.refresh = True
            self.assertEqual(self.ask(), REPLY)
            self.assertEqual(self.thinking_flags()[-2:], [False, True])
            self.assertFalse(self.rec.history[-2]["thinking"])
            self.assertTrue(self.rec.history[-1]["thinking"])
            self.assertEqual(self.rec.history[-1]["retry_reason"], reason)
            first, retry = self.sent[-2:]
            self.assertEqual(first["response_format"], retry["response_format"])
            self.assertEqual(first["messages"], retry["messages"][:-1])
            self.assertEqual(first["max_tokens"], retry["max_tokens"])
            self.assertNotIn("reasoning_effort", retry)
            correction = self.sent[-1]["messages"][-1]["content"]
            self.assertIn(structured.RETRY, correction)
            self.assertIn("主宾语 t1 t3", correction)
            self.assertIn("谓词 t2", correction)
        for refusal in (
            completion(refusal="拒绝"),
            completion(finish="content_filter"),
        ):
            self.responses = [refusal]
            before = len(self.sent)
            self.assertIsNone(self.ask())
            self.assertEqual(self.rec.history[-1]["error"], "refusal")
            self.assertEqual(len(self.sent), before + 1)
            self.assertFalse(self.thinking_flags()[-1])
        self.assertFalse(
            telemetry.GENERATION["chat_template_kwargs"]["enable_thinking"]
        )

    def test_service_failure_does_not_trigger_thinking(self):
        self.responses = [httpx.Response(503), completion()]
        self.assertEqual(self.ask(), REPLY)
        self.assertEqual(self.thinking_flags(), [False, False])
        self.assertEqual(self.rec.history[-1]["retry_reason"], "HTTPStatusError")
        self.calls.refresh = True
        self.responses = [httpx.Response(200, text="bad gateway"), completion()]
        self.assertEqual(self.ask(), REPLY)
        self.assertEqual(self.thinking_flags(), [False] * 4)

    def test_retry_log_rejects_spurious_thinking_or_extra_attempt(self):
        self.responses = [completion({}), completion()]
        self.assertEqual(self.ask(), REPLY)
        first, retry = self.rec.history
        summary = {
            "first_valid": 0,
            "final_valid": 1,
            "thinking_retries": assist.thinking_retries(self.rec.history),
        }
        assist_report.verify_retries(self.rec.history, summary)
        for bad in (
            [dict(first, thinking=True), retry],
            [first, dict(retry, thinking=False)],
            [first, dict(retry, retry_reason="invalid_json")],
            [first, retry, dict(retry, attempt=3)],
            [first, dict(retry, batch="P2_0/ids")],
            [dict(first, error="refusal"), dict(retry, retry_reason="refusal")],
            [first, dict(retry, seconds=retry["seconds"] + 1)],
        ):
            with self.assertRaises(ValueError):
                assist_report.verify_retries(bad, summary)
        self.assertEqual(summary["thinking_retries"]["reasoning_reported"], 0)

    def test_thinking_is_local_to_the_failed_method_and_cached_by_policy(self):
        self.responses = [
            completion({}),
            completion(dict(REPLY, needs_discovery=True)),
            completion("invalid"),
            completion({"relations": []}),
            votes(),
        ]
        raw = assist.discover(SEG, self.calls, "ids", table=TABLE)
        rows = assist.process(SEG, raw, self.calls)
        self.assertEqual(self.thinking_flags(), [False, True, False, True])
        self.assertNotIn("chat_template_kwargs", self.sent[-1])
        self.assertEqual(rows[0]["status"], "pending")
        self.assertEqual(rows[0]["decision"], "accept")
        stats = assist.thinking_retries(self.rec.history)
        self.assertEqual(stats["attempts"], 2)
        self.assertEqual(stats["valid"], 2)
        self.assertEqual(stats["empty"], 1)
        self.assertEqual(stats["triggers"], {"schema": 1, "invalid_json": 1})
        self.rec.remaining = 0
        cached = assist.discover(SEG, self.calls, "ids", table=TABLE)
        self.assertEqual(
            [r["request"]["status"] for r in cached["records"]], ["cached", "cached"]
        )
        self.calls.info["thinking_on_failure"] = False
        self.assertIsNone(self.ask())
        self.assertEqual(self.calls.events[-1]["status"], "budget")
        self.assertEqual(len(self.sent), 5)

    def test_no_retry_on_valid_but_ungrounded_relation(self):
        self.responses = [completion(dict(REPLY, relations=[dict(ROW, object="t1")]))]
        raw = assist.discover(SEG, self.calls, "ids", table=TABLE)
        rows = assist.process(SEG, raw, self.calls)
        self.assertEqual(rows[0]["kind"], "invalid")
        self.assertEqual(self.thinking_flags(), [False])

    def test_failure_does_not_cache_or_turn_into_empty(self):
        self.responses = [
            completion("bad"),
            completion("bad"),
            completion(dict(REPLY, relations=[])),
        ]
        self.assertIsNone(self.ask())
        self.assertEqual(self.calls.events[-1]["status"], "failed")
        self.assertEqual(self.ask()["relations"], [])
        self.assertEqual(self.ask()["relations"], [])
        self.assertEqual(self.calls.events[-1]["status"], "cached")
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.thinking_flags(), [False, True, False])
        self.assertEqual(assist.thinking_retries(self.rec.history)["valid"], 0)

    def test_unsupported_endpoint_and_budget(self):
        self.responses = [httpx.Response(422)]
        self.assertIsNone(self.ask())
        self.assertIsNone(self.ask())
        self.assertEqual(self.calls.events[-1]["status"], "endpoint_disabled")
        self.assertEqual(len(self.sent), 1)
        self.calls.blocked.clear()
        self.responses = [completion("invalid")]
        self.rec.remaining = 1
        self.assertIsNone(self.ask())
        self.assertEqual(self.rec.remaining, 0)
        self.assertIsNone(self.ask())
        self.assertEqual(self.calls.events[-1]["status"], "budget")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.thinking_flags(), [False, False])

    def test_open_fallback_and_no_implicit_upgrade(self):
        def ref(v):
            return {"text": v, "left": "", "right": ""}

        row = dict(ROW, subject=ref("甲"), predicate=ref("包含"), object=ref("乙"))
        self.responses = [
            completion(dict(REPLY, needs_discovery=True)),
            completion({"relations": [row]}),
            votes(),
        ]
        with patch.object(assist, "inventory", return_value=TABLE):
            proposal = assist.discover(SEG, self.calls, "ids")
        self.assertEqual([r["mode"] for r in proposal["records"]], ["ids", "open"])
        a, b = assist.process(SEG, proposal, self.calls)
        self.assertEqual(
            (a["decision"], a["status"], b["kind"]), ("accept", "pending", "duplicate")
        )
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(
            self.sent[-1]["state"]["候选"]["句内主谓宾区间"], [[0, 1], [1, 3], [3, 4]]
        )
        self.assertNotIn("P0", str(self.sent[-1]))
        self.rec.remaining = 0
        a, b = assist.process(SEG, proposal, self.calls)
        self.assertEqual(a["request"]["status"], "cached")
        # A changed P0 must be checked even when both model answers are cached.
        seg = dict(SEG, prior=[accepted(aligned(), status="pending")])
        a, b = assist.process(seg, proposal, self.calls)
        self.assertEqual((a["kind"], b["kind"]), ("pending", "pending"))
        self.assertNotIn("decision", a)
        self.assertEqual(len(self.sent), 3)

    def test_missing_inventory_does_not_require_lexicon_membership(self):
        self.responses = [completion({"relations": []})]
        with patch.object(assist, "inventory", return_value={}):
            raw = assist.discover(SEG, self.calls, "ids")
        self.assertEqual(raw["records"][0]["mode"], "open")
        self.assertNotIn("spans", self.sent[0]["messages"][1]["content"])
        self.assertEqual(assist.process(SEG, raw, self.calls), [])

    def test_model_overlap_protected_and_subset_eligible(self):
        rows = [ROW, dict(ROW, subject="t3", object="t1"), dict(ROW, subject="t3")]
        raw = {
            "records": [{"mode": "ids", "reply": dict(REPLY, relations=rows)}],
            "table": TABLE,
        }
        results = assist.process(SEG, raw, self.calls)
        self.assertEqual(
            [c["kind"] for c in results], ["conflict", "conflict", "invalid"]
        )
        self.assertFalse(self.sent)
        self.assertEqual(review.safe(" =SUM(1)"), "' =SUM(1)")

    def test_partial_decider_budget_is_not_a_model_vote(self):
        self.rec.remaining = 0
        raw = {
            "key": "P1_8",
            "records": [{"reply": REPLY, "mode": "ids"}],
            "table": TABLE,
        }
        rows = assist.process(SEG, raw, self.calls)
        self.assertEqual(rows[0]["request"]["status"], "budget")
        telemetry.append(self.path / "proposals.jsonl", raw)
        telemetry.append(
            self.path / "results.jsonl",
            {"key": "P1_8", "rows": rows, "text": SEG["text"]},
        )
        self.assertEqual(review.export(self.path), {"四问未完成": 1})
        self.assertFalse(self.sent)

    def test_cache_context_and_damage(self):
        self.responses = [completion()]
        self.assertEqual(self.ask(), REPLY)
        self.rec.remaining = 0
        self.assertEqual(self.ask(), REPLY)
        self.assertIsNone(self.calls.qwen(dict(SEG, text="甲包含丙。"), TABLE, "ids"))
        self.assertIsNone(self.calls.qwen(dict(SEG, corpus_version="v2"), TABLE, "ids"))
        self.assertIsNone(self.calls.qwen(SEG, dict(TABLE, t4=TABLE["t3"]), "ids"))
        with patch.object(structured, "VERSION", "new"):
            self.assertIsNone(self.ask())
        self.calls.info["qwen_model"] = "second"
        self.assertIsNone(self.ask())
        self.calls.info.update(models.model_config())
        next(self.path.glob("cache/qwen/*.json")).write_text("bad", encoding="utf8")
        self.assertIsNone(self.ask())
        self.assertEqual(len(self.sent), 1)

    def test_decider_failure_and_ambiguity(self):
        self.responses = [httpx.Response(500), httpx.Response(500)]
        raw = {"records": [{"reply": REPLY, "mode": "ids"}], "table": TABLE}
        c = assist.process(SEG, raw, self.calls)[0]
        self.assertEqual(
            (c["decision"], c["status"], c["request"]["status"]),
            ("review", "pending", "failed"),
        )
        raw = {
            "records": [
                {
                    "reply": {
                        "relations": [
                            dict(ROW, subject="甲", predicate="包含", object="乙")
                        ]
                    },
                    "mode": "surface",
                }
            ],
            "table": {},
        }
        c = assist.process(dict(SEG, text="甲包含乙，甲。"), raw, self.calls)[0]
        self.assertEqual((c["kind"], c["reason"]), ("invalid", "ambiguous"))
        self.assertEqual(len(self.sent), 2)

    def test_run_replay_and_no_inference_when_budget_exhausted(self):
        g = {
            "documents": {"d": {"digest": "sha", "corpus_version": "cv"}},
            "relation_candidates": [],
            "mentions": [],
        }
        source = g, "d", [Unit("P1", "", "甲包含乙。乙包含丙。")]
        folder = self.path / "a"
        args = assist.parser().parse_args(
            [
                str(folder),
                "--all",
                "--mode",
                "surface",
                "--cache",
                str(self.path / "local"),
                "--budget",
                "0",
            ]
        )
        with (
            patch.object(assist, "source", return_value=source),
            patch.object(
                assist,
                "probe",
                return_value=("loopback", dict(models.model_config(), generation={})),
            ),
            patch.object(assist, "monitor"),
            patch.object(telemetry.Recorder, "post", side_effect=AssertionError),
        ):
            assist.run(args)
            rows = read_jsonl(folder / "results.jsonl")
            settings = assist.load(folder / "run.json")
            self.assertEqual(settings["version"], assist.VERSION)
            self.assertTrue(settings["thinking_on_failure"])
            self.assertEqual(
                settings["thinking_errors"], sorted(structured.THINKING_ERRORS)
            )
            self.assertEqual(
                assist.load(folder / "summary.json")["qwen"]["thinking_retries"][
                    "attempts"
                ],
                0,
            )
            self.assertEqual([r["status"] for r in rows], ["unprocessed"] * 2)
            args.replay = folder
            args.folder = self.path / "b"
            assist.run(args)
            self.assertEqual(rows, read_jsonl(args.folder / "results.jsonl"))
            (folder / "proposals.jsonl").write_text("", encoding="utf8")
            args.folder = self.path / "c"
            with self.assertRaisesRegex(ValueError, "摘要"):
                assist.run(args)


if __name__ == "__main__":
    unittest.main()
