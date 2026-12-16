"""Interleaved, uncached Thinking comparison on the pinned 59 T-028 segments."""

import argparse
from pathlib import Path
from time import perf_counter

from backend import models
from backend.documents import ROOT

from . import assist, structured
from .propose import T028, fingerprint, load, save
from .selection import inventory, plan
from .telemetry import Recorder, monitor, probe

ARMS = ("off", "on")
REFERENCE = ROOT / "outputs/p1.1-1.3/confirm"


class PairedRecorder(Recorder):
    """Record request equivalence and execution signals, never generated reasoning text."""

    def post(self, url, **kwargs):
        body = kwargs["json"]
        if self.log["stage"] == "qwen":
            options = body["chat_template_kwargs"].copy()
            self.log["thinking"] = options.pop("enable_thinking")
            self.log["paired_hash"] = fingerprint(
                dict(body, chat_template_kwargs=options)
            )
        response = super().post(url, **kwargs)
        if self.log["stage"] == "qwen" and response.is_success:
            choices = response.json().get("choices")
            message = (
                choices[0].get("message")
                if isinstance(choices, list)
                and choices
                and isinstance(choices[0], dict)
                else None
            )
            self.log["reasoning_present"] = bool(
                isinstance(message, dict)
                and (message.get("reasoning_content") or message.get("reasoning"))
            )
        return response


def inputs(folder):
    args = assist.parser().parse_args([str(folder)])
    graph, doc, units = assist.source(args)
    segments = plan(graph, units, doc)
    schedule = [
        {k: s[k] for k in ("unit", "offset", "key", "skip", "reasons")}
        for s in segments
    ]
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
    old = load(REFERENCE / "summary.json")["run"]
    if (
        len(selected) != 59
        or schedule != load(REFERENCE / "plan.json")
        or fingerprint(graph) != T028
        or old["identity"] != identity
    ):
        raise ValueError("T-028 输入或选句计划已变化")
    return old, schedule, selected


def run(folder):
    old, schedule, selected = inputs(folder)
    tables = {s["key"]: inventory(s) for s in selected}
    common = {"max_tokens": structured.MAX_TOKENS, "temperature": 0}
    if (
        old["prompt"] != structured.BASE
        or old["instructions"] != structured.INSTRUCTIONS
        or (old["retry_prompt"], old["retry_roles"])
        != (structured.RETRY, structured.ROLE_RETRY)
    ):
        raise ValueError("提示或重试策略变化")
    with models.model_client(trust_env=False) as client:
        origin, health = probe(client)
        if any(
            not health.get(k) or health[k] != old[k]
            for k in (
                "qwen_model",
                "decider_model",
                "decider_protocol",
                "qwen",
                "decider",
            )
        ):
            raise ValueError("模型或端点信息与对照配置不一致")
        folder.mkdir(parents=True, exist_ok=False)
        start = perf_counter()
        runners = {}
        elapsed = dict.fromkeys(ARMS, 0.0)
        for arm in ARMS:
            root = folder / arm
            root.mkdir()
            gen = dict(common, chat_template_kwargs={"enable_thinking": arm == "on"})
            info = dict(
                old,
                **health,
                thinking_on_failure=False,
                generation_settings_hash=fingerprint(gen),
                arm=arm,
                table_hash=fingerprint(tables),
                refresh=True,
                replay=None,
            )
            info["generation"] = gen
            save(root / "run.json", info)
            save(root / "plan.json", schedule)
            recorder = PairedRecorder(client, root, start)
            runners[arm] = assist.Calls(recorder, info, root / "cache", refresh=True)
        with monitor(origin, folder, start):
            for n, seg in enumerate(selected):
                for arm in ARMS[:: 1 if n % 2 == 0 else -1]:
                    before = perf_counter()
                    calls = runners[arm]
                    raw = assist.discover(seg, calls, "ids", table=tables[seg["key"]])
                    status, rows = assist.record_segment(folder / arm, seg, raw, calls)
                    elapsed[arm] += perf_counter() - before
                    print(
                        n + 1,
                        seg["key"],
                        arm,
                        status,
                        len(rows),
                        round(elapsed[arm], 2),
                        flush=True,
                    )
        total = perf_counter() - start
    for arm, calls in runners.items():
        root = folder / arm
        (root / "hardware.jsonl").write_bytes((folder / "hardware.jsonl").read_bytes())
        assist.finish(root, schedule, calls, elapsed[arm])
    save(
        folder / "pair.json",
        {
            "seconds": total,
            "active_seconds": elapsed,
            "segments": len(selected),
            "order": "off/on then on/off, alternating by segment",
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description="T-028 逐句交替开关 Thinking，独立执行两组全部推理"
    )
    cli.add_argument("folder", type=Path)
    run(cli.parse_args().folder)
