"""Exercise the paired runner and the audit without external processes or a GPU."""

import json
import tempfile
import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

from backend import models
from evaluate_relations import read_jsonl
from experiments.p1 import assist, structured, thinking
from experiments.p1 import thinking_report as report
from experiments.p1.propose import load
from test_p1_assist import REPLY, SEG, TABLE, votes


def response(enabled, data, finish="stop"):
    message = {"content": json.dumps(data)}
    if enabled:
        message["reasoning_content"] = "never-save-in-log"
    return httpx.Response(
        200,
        json={
            "choices": [{"message": message, "finish_reason": finish}],
            "usage": {
                "prompt_tokens": 9,
                "completion_tokens": 76 if enabled else 44,
                "completion_tokens_details": {"reasoning_tokens": 32 if enabled else 0},
            },
        },
    )


def qwen(key, at, *, enabled, attempt=1, error=None, method="ids"):
    row = {
        "batch": f"{key}/{method}",
        "paired_hash": f"{key}/{method}/{attempt}",
        "at": at,
        "seconds": 2.5,
        "stage": "qwen",
        "attempt": attempt,
        "thinking": enabled,
        "usage": {
            "prompt_tokens": 9,
            "completion_tokens": 44,
            "completion_tokens_details": {"reasoning_tokens": 32 if enabled else 0},
        },
    }
    if error:
        row["error"] = error
    return row


class ThinkingTests(unittest.TestCase):
    def test_config_cache_and_confidentiality(self):
        def handle(req):
            body = json.loads(req.content)
            flag = body["chat_template_kwargs"]["enable_thinking"]
            self.assertTrue(body["response_format"]["json_schema"]["strict"])
            self.assertEqual(body["max_tokens"], 1536)
            self.assertNotIn("reasoning_effort", body)
            return response(flag, REPLY)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", {"QWEN4_BASE_URL": "http://localhost/v1"}),
            httpx.Client(transport=httpx.MockTransport(handle)) as client,
        ):
            root = Path(tmp)
            rec = thinking.PairedRecorder(client, root, perf_counter())
            for flag in (True, False, True, False):
                config = models.model_config()
                config["generation"] = {
                    "chat_template_kwargs": {"enable_thinking": flag}
                }
                calls = assist.Calls(rec, config, root / "cache")
                self.assertEqual(calls.qwen(SEG, TABLE, "ids"), REPLY)
            self.assertEqual(len(rec.history), 2)
            self.assertEqual(
                rec.history[0]["paired_hash"], rec.history[1]["paired_hash"]
            )
            self.assertEqual(
                [r["reasoning_present"] for r in rec.history], [True, False]
            )
            self.assertEqual([report.reasoning(r) for r in rec.history], [32, 0])
            self.assertFalse(
                structured.GENERATION["chat_template_kwargs"]["enable_thinking"]
            )
            for file in root.rglob("*"):
                if file.is_file():
                    self.assertNotIn("never-save-in-log", file.read_text("utf8"))

    def test_alternation_retry_and_supplement(self):
        activity = []

        def handle(req):
            body = json.loads(req.content)
            if "questions" in body:
                return votes()
            enabled = body["chat_template_kwargs"]["enable_thinking"]
            activity.append(enabled)
            if len(activity) == 1:
                return response(enabled, {}, finish="length")
            if len(activity) == 3:
                return response(enabled, dict(REPLY, needs_discovery=True))
            if len(activity) == 4:
                return response(enabled, {"relations": []})
            return response(enabled, REPLY)

        config = dict(
            models.model_config(), qwen={"status": "ok"}, decider={"status": "ok"}
        )
        old = dict(
            config,
            prompt=structured.BASE,
            instructions=structured.INSTRUCTIONS,
            retry_prompt=structured.RETRY,
            retry_roles=structured.ROLE_RETRY,
        )
        segs = [
            dict(SEG, reasons=["manual"]),
            dict(SEG, key="P2_8", unit="P2", reasons=["manual"]),
        ]
        schedule = [{"key": x["key"], "skip": ""} for x in segs]

        def monitor(_origin, folder, _start):
            (folder / "hardware.jsonl").touch()
            return nullcontext()

        env = {
            "QWEN4_BASE_URL": "http://127.0.0.1/v1",
            "DECIDER_URL": "http://127.0.0.1/v1/decisions",
            "DECIDER_PROTOCOL": "native",
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", env),
            patch.object(thinking, "inputs", return_value=(old, schedule, segs)),
            patch.object(thinking, "inventory", return_value=TABLE) as inventory,
            patch.object(
                models,
                "model_client",
                return_value=httpx.Client(transport=httpx.MockTransport(handle)),
            ),
            patch.object(thinking, "probe", return_value=("http://127.0.0.1", config)),
            patch.object(thinking, "monitor", side_effect=monitor),
        ):
            root = Path(tmp) / "pair"
            thinking.run(root)
            self.assertEqual(activity, [False, False, True, True, True, False])
            self.assertEqual(inventory.call_count, 2)
            req = {a: read_jsonl(root / a / "requests.jsonl") for a in thinking.ARMS}
            cases, n = report.compare_requests(["P1_8", "P2_8"], req)
            self.assertEqual(n, 2)
            self.assertEqual(
                report.paired(cases, "first")["outcomes"], {"on_only": 1, "both": 1}
            )
            self.assertEqual(report.paired(cases, "last")["outcomes"], {"both": 2})
            self.assertEqual(report.measure(req["on"], cases["on"])["supplements"], 1)
            self.assertEqual(cases["on"]["P1_8"]["proposals"], 1)
            self.assertEqual(cases["on"]["P1_8"]["discovery"], "complete")
            self.assertEqual(
                report.measure(req["off"], cases["off"])["reasoning_tokens"], 0
            )
            self.assertEqual(load(root / "off" / "summary.json")["qwen"]["retries"], 1)
            for a in thinking.ARMS:
                self.assertEqual(
                    load(root / a / "summary.json")["decisions"], {"accept": 2}
                )

    def test_mismatch_and_illegal_retry_fail_closed(self):
        req = {"off": [qwen("k", 0, enabled=False)], "on": [qwen("k", 4, enabled=True)]}
        for change in (
            {"paired_hash": "edited"},
            {"thinking": False},
            {"at": -2},
            {"attempt": 2},
        ):
            other = deepcopy(req)
            other["on"][0].update(change)
            with self.assertRaises(ValueError):
                report.compare_requests(["k"], other)
        req["on"].append(qwen("k", 7, enabled=True, attempt=2))
        with self.assertRaises(ValueError):
            report.compare_requests(["k"], req)

    def test_supplement_failure_is_not_a_primary_failure(self):
        rows = [
            qwen("k", 0, enabled=True),
            qwen("k", 3, method="open", enabled=True, error="schema"),
            qwen("k", 6, method="open", attempt=2, enabled=True, error="incomplete"),
        ]
        cases = report.split_requests(["k"], rows, True)
        data = report.measure(rows, cases)
        self.assertEqual(data["primary_valid"], 1)
        self.assertEqual(data["all_valid"], 0)
        self.assertEqual(data["supplement_failures"], 1)
        self.assertEqual(cases["k"]["discovery"], "partial")
        self.assertEqual(data["reasoning_tokens"], 96)
        self.assertEqual(data["model_seconds"], 7.5)
        del rows[0]["usage"]
        self.assertEqual(report.measure(rows, cases)["reported"], 2)

    def test_empty_and_failed_are_distinct(self):
        rows = [
            dict(qwen("a", 0, enabled=True), returned=0),
            qwen("b", 3, enabled=True, error="schema"),
            qwen("b", 6, enabled=True, attempt=2, error="schema"),
            dict(qwen("c", 9, enabled=True), returned=0),
            dict(qwen("c", 12, enabled=True, method="open"), returned=2),
        ]
        cases = report.split_requests(["a", "b", "c"], rows, True)
        self.assertEqual(cases["a"]["discovery"], "empty")
        self.assertEqual(cases["b"]["discovery"], "partial")
        self.assertEqual(cases["c"]["discovery"], "complete")
        self.assertEqual(cases["c"]["proposals"], 2)
        self.assertEqual(report.measure(rows, cases)["primary_valid"], 2)

    def test_paired_test_is_symmetric(self):
        a = {k: {"first": "ok"} for k in range(6)}
        b = {k: {"first": "schema"} for k in range(6)}
        self.assertEqual(
            report.paired({"off": a, "on": b}, "first")["exact_p"], 0.03125
        )
        self.assertEqual(
            report.paired({"off": b, "on": a}, "first")["exact_p"], 0.03125
        )
        self.assertEqual(report.paired({"off": a, "on": a}, "first")["exact_p"], 1)


if __name__ == "__main__":
    unittest.main()
