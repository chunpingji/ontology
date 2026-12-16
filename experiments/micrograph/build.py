"""Replay a saved run without network or database access. Keep derived edges separate."""

import argparse
import csv
import json
import re
from collections import Counter
from itertools import product
from pathlib import Path

from backend import open_relations
from backend.documents import SAMPLE, digest, read_units
from experiments.p1 import structured
from experiments.p1.propose import load, save

from . import extract


def lines(path):
    return [
        json.loads(s, object_pairs_hook=structured.unique_pairs)
        for s in path.read_text(encoding="utf8").splitlines()
    ]


def verified_run(folder):
    info = load(folder / "snapshot.json")
    data = SAMPLE.read_bytes()
    if info["document"]["sha256"] != digest(data):
        raise ValueError("原件 SHA-256 变化")
    units = read_units(SAMPLE.name, data)
    windows = list(extract.windows(units, info["predicate"]["expressions"]))
    answers = lines(folder / "answers.jsonl")
    fmt = load(folder / "response_format.json")
    if (
        len(answers) != len(windows)
        or len(windows) != info["focus_count"]
        or len(units) != info["units"]
        or fmt != extract.response_format(info)
        or load(folder / "member_format.json") != extract.MEMBER_FORMAT
    ):
        raise ValueError("抽取规格或原文覆盖不一致")
    keys = []
    for frame, item in zip(windows, answers):
        if any(item[k] != v for k, v in frame.items()):
            raise ValueError("输入偏离原件 " + frame["id"])
        keys.append(item["id"])
        if not structured.validate(item["answer"], fmt["json_schema"]["schema"]):
            raise ValueError("结构不合规 " + item["id"])
        if extract.member_input(frame, item["answer"]):
            keys.append(item["id"] + "/members")
            if not structured.validate(
                item["listing"], extract.MEMBER_FORMAT["json_schema"]["schema"]
            ):
                raise ValueError("成员名单不合规")
        elif item["listing"] is not None:
            raise ValueError("没有前句名单依据")
    logs = lines(folder / "requests.jsonl")
    valid = [r for r in logs if "error" not in r]
    if [r["batch"] for r in valid] != keys:
        raise ValueError("请求与响应不匹配")
    thinking = info["generation"]["chat_template_kwargs"]["enable_thinking"]
    for r in valid:
        if (
            r["status"] != 200
            or r["finish"] != "stop"
            or r["model"] != info["model"]
            or r["thinking"] != thinking
        ):
            raise ValueError("请求未正常结束或模型不符")
        if thinking and (
            r["reasoning_effort"] != "xhigh"
            or r["template_effort"] != "xhigh"
            or info["generation"] != extract.generation("xhigh")
        ):
            raise ValueError("推理强度不符")
    return info, answers, logs


def span(text, start):
    return {"text": text, "start": start, "end": start + len(text)}


def locate(word, text, start):
    return structured.reference(word, {"text": text, "offset": start}, {}, "surface")


def members(item, group):
    """Require the complete adjacent enumeration. Never project subset statements."""
    listing = item["listing"]
    if not listing or not listing["members"]:
        return []
    previous = item["previous"]
    found = re.search(
        re.escape(group) + r"病?[^。！？]*?病原包括([^，。！？]+?)(?:等)?[。！？]?$",
        previous,
    )
    if not found or re.search(r"部分|有些|少数|仅|某些|个别", item["input"]["left"]):
        raise ValueError("群体或成员范围缺少依据")
    expected = re.split("、|和|及", found[1])
    if (
        expected != listing["members"]
        or len(set(expected)) != len(expected)
        or group in expected
        or any(not w.strip() for w in expected)
    ):
        raise ValueError("模型名单与原文列举不一致")
    return [locate(w, previous, item["previous_start"]) for w in expected]


def ground(item, row, rejected):
    raw = item["input"]
    left, trigger, right = (raw[k] for k in ("left", "trigger", "right"))
    pos = item["trigger_start"]
    start = pos - len(left)
    fragment = left + trigger + right
    if not row["subjects"] or not row["objects"]:
        raise ValueError("主宾语为空")
    if re.search(r"(?:不|未|不会|不能|未能|不能证明|可能|或许|尚未)(?:直接)?$", left):
        raise ValueError("非肯定语境")
    subjects = [locate(s, left, start) for s in dict.fromkeys(row["subjects"])]
    if any(s["text"].endswith(("病", "感染", "剂量", "给药量")) for s in subjects):
        raise ValueError("主语不符合病原类型")
    objects = []
    for obj in dict.fromkeys(row["objects"]):
        try:
            objects.append(locate(obj, right, pos + len(trigger)))
        except ValueError as exc:
            for subject in subjects:
                rejected.append(
                    {
                        "focus": item["id"],
                        "subject": subject["text"],
                        "object": obj,
                        "reason": "object_scope:" + str(exc),
                    }
                )
    if not objects:
        return
    names = members(item, subjects[0]["text"])
    qualifiers = list(dict.fromkeys(row["qualifiers"]))
    if left.endswith("甚至") and not any("甚至" in q for q in qualifiers):
        qualifiers.append("甚至")
    hints = [locate(q, fragment, start) for q in qualifiers]
    yield {
        "unit": item["unit"],
        "location": item["location"],
        "clause": span(fragment, start),
        "trigger": span(trigger, pos),
        "previous": span(item["previous"], item["previous_start"]) if names else None,
        "subjects": subjects,
        "objects": objects,
        "members": names,
        "qualifiers": sorted(hints, key=lambda q: q["start"]),
    }


def assemble(folder):
    info, answers, logs = verified_run(folder)
    lookup = load(folder / "lookup.json")
    cfg = lookup["mapping"]
    p = info["predicate"]
    if p not in cfg["predicates"] or cfg["version"] != info["ontology_version"]:
        raise ValueError("本体快照不一致")
    nodes, edges, evidence, rejected = {}, [], {}, []

    def node(role, name):
        key = (role, name)
        if key not in nodes:
            records = lookup["lexicon"][name]
            record = records[0] if len(records) == 1 else {}
            binding = record.get("ontology_binding") or {}
            active = binding.get("class_id") or record.get("type_id")
            nodes[key] = {
                "id": f"N{len(nodes) + 1:02}",
                "name": name,
                "class_id": info[role]["id"],
                "class_name": info[role]["name"],
                "concept": record.get("concept"),
                "lexicon_type": record.get("type"),
                "active_type_id": active if active in cfg["ancestors"] else None,
                "binding": binding or None,
            }
        return nodes[key]

    def edge(site, sub, obj, parent=None):
        source, target = node("subject", sub["text"]), node("object", obj["text"])
        verb = evidence[site]["trigger"]["text"]
        # Never feed model-suggested classes back into the workbench's type check.
        actual = {
            n["id"]: {"type_id": n["active_type_id"], "ontology_binding": n["binding"]}
            for n in (source, target)
        }
        mapping = {
            "raw_predicate": verb,
            "subject": source["id"],
            "object": target["id"],
        }
        open_relations.map_predicate(mapping, actual, cfg)
        key = f"E{len(edges) + 1:02}"
        edges.append(
            {
                "id": key,
                "source": source["id"],
                "target": target["id"],
                "subject": sub["text"],
                "predicate": p["name"],
                "predicate_id": p["id"],
                "object": obj["text"],
                "raw_predicate": verb,
                "basis": "expanded" if parent else "direct",
                "derived_from": parent,
                "evidence": site,
                "subject_span": sub,
                "object_span": obj,
                "mapping_status": mapping["mapping_status"],
                "review_status": "unreviewed",
            }
        )
        return key

    for item in answers:
        for idx, row in enumerate(item["answer"]["relations"], 1):
            site = f"{item['id']}/{idx}"
            for ev in ground(item, row, rejected):
                evidence[site] = ev
                for s, o in product(ev["subjects"], ev["objects"]):
                    parent = edge(site, s, o)
                    for member in ev["members"]:
                        edge(site, member, o, parent)

    graph = {
        "schema_version": "1.0",
        "document": info["document"],
        "ontology": {
            k: info[k]
            for k in (
                "class_revision",
                "ontology_version",
                "subject",
                "predicate",
                "object",
            )
        },
        "model": info["model"],
        "generation": info["generation"],
        "nodes": list(nodes.values()),
        "edges": edges,
        "evidence": evidence,
    }
    audit = {
        "units": info["units"],
        "focused_units": len({a["unit"] for a in answers}),
        "occurrences": len(answers),
        "empty": [a["id"] for a in answers if not a["answer"]["relations"]],
        "requests": len(logs),
        "retries": sum(r["attempt"] > 1 for r in logs),
        "seconds": round(sum(r["seconds"] for r in logs), 2),
        "prompt_tokens": sum(r["usage"]["prompt_tokens"] for r in logs if "usage" in r),
        "completion_tokens": sum(
            r["usage"]["completion_tokens"] for r in logs if "usage" in r
        ),
        "reasoning_tokens": sum(
            r["usage"]["completion_tokens_details"]["reasoning_tokens"]
            for r in logs
            if "usage" in r
        ),
        "nodes": len(nodes),
        "edges": len(edges),
        "events": len(evidence),
        "basis": dict(Counter(e["basis"] for e in edges)),
        "binding_status": dict(Counter(e["mapping_status"] for e in edges)),
        "rejected": rejected,
    }
    return graph, audit


# Reference pairs are held outside the model inputs and used only after assembly.
EXAMPLES = list(product(("吸虫", "蛔虫"), ("食欲下降", "精神差", "营养不良", "腹泻")))


def evaluate(graph, audit):
    index = {(e["subject"], e["object"]): e for e in graph["edges"]}
    audit["examples"] = [
        {
            "subject": s,
            "object": o,
            "id": index.get((s, o), {}).get("id"),
            "basis": index.get((s, o), {}).get("basis"),
        }
        for s, o in EXAMPLES
    ]
    audit["example_hits"] = sum(bool(e["id"]) for e in audit["examples"])
    audit["example_direct_hits"] = sum(
        e["basis"] == "direct" for e in audit["examples"]
    )


def export_csv(path, graph, audit):
    by_id = {n["id"]: n for n in graph["nodes"]}
    examples = {e["id"] for e in audit["examples"]}
    edges = sorted(
        graph["edges"],
        key=lambda e: (e["id"] not in examples, e["basis"], e["source"], e["target"]),
    )
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        w = csv.writer(out)
        w.writerow(
            [
                "关系编号",
                "主语",
                "规范谓词",
                "宾语",
                "证据类型",
                "示例命中",
                "原文谓词",
                "限定语",
                "段落",
                "列举依据",
                "因果原文",
                "来源关系",
                "主语起点",
                "主语终点",
                "谓词起点",
                "谓词终点",
                "宾语起点",
                "宾语终点",
                "主语词库ID",
                "宾语词库ID",
                "建议主语类型",
                "本体谓词ID",
                "建议宾语类型",
                "系统类型核验",
                "事实审核",
            ]
        )
        for e in edges:
            ev = graph["evidence"][e["evidence"]]
            s, p, o = e["subject_span"], ev["trigger"], e["object_span"]
            a, b = by_id[e["source"]], by_id[e["target"]]
            listed = e["basis"] == "expanded"
            w.writerow(
                [
                    e["id"],
                    s["text"],
                    e["predicate"],
                    o["text"],
                    "成员展开" if listed else "原文直述",
                    "是" if e["id"] in examples else "",
                    p["text"],
                    " / ".join(q["text"] for q in ev["qualifiers"]),
                    ev["unit"],
                    ev["previous"]["text"] if listed else "",
                    ev["clause"]["text"],
                    e["derived_from"],
                    s["start"],
                    s["end"],
                    p["start"],
                    p["end"],
                    o["start"],
                    o["end"],
                    a["concept"],
                    b["concept"],
                    a["class_name"],
                    e["predicate_id"],
                    b["class_name"],
                    e["mapping_status"],
                    "待审核",
                ]
            )


def run(out, primary, controls):
    graph, audit = assemble(primary)
    evaluate(graph, audit)
    comparisons = {}
    for other in controls:
        g, a = assemble(other)
        if g["document"] != graph["document"] or g["ontology"] != graph["ontology"]:
            raise ValueError("对照实验使用了不同文档或本体")
        for filename in (
            "prompt.txt",
            "member_prompt.txt",
            "response_format.json",
            "member_format.json",
        ):
            if (primary / filename).read_bytes() != (other / filename).read_bytes():
                raise ValueError("对照实验的抽取规格不同")
        evaluate(g, a)
        pairs = {(e["subject"], e["object"], e["basis"]) for e in g["edges"]}
        a["matched_primary_ids"] = [
            e["id"]
            for e in graph["edges"]
            if (e["subject"], e["object"], e["basis"]) in pairs
        ]
        comparisons[other.name] = a
    base = load(primary / "baseline.json")
    audit["baselines"] = {
        b["mode"]: {
            "total": b["total_relations"],
            "literal_matches": len(b["relations"]),
            "mapped": sum(r["mapping_status"] == "mapped" for r in b["relations"]),
            "example_hits": len(
                set(EXAMPLES)
                & {(r["subject_name"], r["object_name"]) for r in b["relations"]}
            ),
        }
        for b in base
    }
    audit["controls"] = comparisons
    out.mkdir(parents=True, exist_ok=True)
    save(out / "graph.json", graph)
    save(out / "summary.json", audit)
    for file in (
        "response_format.json",
        "member_format.json",
        "prompt.txt",
        "member_prompt.txt",
    ):
        (out / file).write_bytes((primary / file).read_bytes())
    export_csv(out / "triples.csv", graph, audit)
    # Reconstruct an actual pair of requests (without HTTP headers or model reasoning).
    example = next((r for r in lines(primary / "answers.jsonl") if r["listing"]), None)
    if example:
        for prefix, data, result in (
            ("event", example["input"], example["answer"]),
            (
                "members",
                extract.member_input(example, example["answer"]),
                example["listing"],
            ),
        ):
            file, prompt = (
                ("response_format.json", "prompt.txt")
                if prefix == "event"
                else ("member_format.json", "member_prompt.txt")
            )
            request = extract.request_body(
                graph,
                (primary / prompt).read_text(encoding="utf8"),
                data,
                load(primary / file),
            )
            save(out / f"{prefix}.request.json", request)
            save(out / f"{prefix}.answer.json", result)
    template = Path(__file__).with_name("viewer.html")
    if template.exists():
        payload = json.dumps(
            {"graph": graph, "audit": audit}, ensure_ascii=False, separators=(",", ":")
        ).replace("<", "\\u003c")
        (out / "index.html").write_text(
            template.read_text(encoding="utf8").replace("__PAYLOAD__", payload),
            encoding="utf8",
        )
    print({k: v for k, v in audit.items() if k not in ("examples", "controls")})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="只读校验归档并导出候选关系")
    cli.add_argument("out", type=Path)
    cli.add_argument("primary", type=Path)
    cli.add_argument("controls", type=Path, nargs="*")
    args = cli.parse_args()
    run(args.out, args.primary, args.controls)
