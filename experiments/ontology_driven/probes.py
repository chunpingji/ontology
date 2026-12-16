"""Isolated verification only. Nothing from this file is imported by the extraction engine."""

import argparse
from pathlib import Path
from time import perf_counter

from backend import models, nlp, store
from backend.documents import Unit, digest, read_units
from experiments.p1 import structured
from experiments.p1.propose import load, save

from . import compile as compiler
from .run import focus_frames, plans_from

CONTEXT = """请根据给定的属性定义，独立判断完整上下文能支持哪些实体对。可查看前句和本句，按语义方向逐对提取 focus 标出的这一处表达，实体与限定语须为上下文中连续的原词。相同概念的跨句回指可以解析。严格区分文献陈述与未说明的可能性，不另加知识或推理公理。若无足够证据，返回空 relations。只返回 JSON 实例。"""
HERE = Path(__file__).parent


def inputs(out, source):
    settings, plans = plans_from(out)
    batch = load(out / "inputs.json")
    src = source.read_bytes()
    if digest(src) != batch["document"]["sha256"]:
        raise ValueError("原件变化")
    tests = load(HERE / "checks/controls.json")
    synthetic = tests["synthetic"]
    # The text alone goes into the regular candidate and prompt pipeline.
    frames = focus_frames(
        [Unit(t["id"], "synthetic", t["text"]) for t in synthetic], plans
    )["frames"]
    target = tests["context"]
    f = next(
        r
        for r in batch["frames"]
        if r["unit"] == target["unit"] and r["trigger_start"] == target["offset"]
    )
    original = next(u for u in read_units(source.name, src) if u.code == f["unit"])
    parsed = nlp.model(nlp.language(original.text), False)(original.text)
    previous = [s.text for s in parsed.sents if s.end_char <= f["start"]][-1]
    frames.insert(0, dict(f, id="context", data={"previous": previous, **f["data"]}))
    for frame in frames:
        plan = next(p for p in plans if p["key"] == frame["plan"])
        system = plan["system"]
        if frame["id"] == "context":
            if plan["status"] != "published":
                raise ValueError("试验只接受生效定义")
            system = (
                CONTEXT
                + "\n属性定义\n"
                + store.pack(plan["card"])
                + "\n标注提示\n"
                + store.pack(plan["generated"])
            )
        yield (
            frame,
            compiler.payload(
                settings["model"], system, frame["data"], plan["response_format"]
            ),
        )


def run(out, source):
    probes = out / "probes"
    probes.mkdir(exist_ok=True)
    tests = load(HERE / "checks/controls.json")
    expected = {t["id"]: t["expected"] for t in tests["synthetic"]}
    results = []
    with models.model_client(trust_env=False) as client:
        recorder = compiler.Recorder(client, probes, perf_counter())
        for f, body in inputs(out, source):
            key = f["id"]
            compiler.write_once(probes / (key + ".request.json"), body)
            path = probes / (key + ".answer.json")
            if path.exists():
                answer = load(path)
            else:
                answer = compiler.ask(recorder, key, "probe", body)
                save(path, answer)
            if not structured.validate(
                answer, body["response_format"]["json_schema"]["schema"]
            ):
                raise ValueError("结构无效")
            triples = [
                [r["subject"], r["predicate"], r["object"]] for r in answer["relations"]
            ]
            target = expected.get(f["unit"])
            results.append(
                {
                    "id": key,
                    "plan": f["plan"],
                    "triples": triples,
                    "expected": target,
                    "exact": None
                    if target is None
                    else sorted(triples) == sorted(target),
                }
            )
            print(results[-1], flush=True)
    save(probes / "results.json", results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="独立的上下文验证和合成对照")
    cli.add_argument("folder", type=Path)
    cli.add_argument("source", type=Path)
    args = cli.parse_args()
    run(args.folder, args.source)
