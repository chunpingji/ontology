"""Build document-local candidate edges and replay their input and provenance checks."""

import json
import re
from collections import Counter, defaultdict, deque

from backend import open_relations, store
from backend.documents import digest, read_units
from experiments.p1 import structured
from experiments.p1.propose import load

from . import compile as compiler
from .run import plans_from


def source_span(text, start):
    return {"text": text, "start": start, "end": start + len(text)}


def positions(frame, surface):
    if not surface.strip() or not any(c.isalnum() for c in surface):
        raise ValueError("empty_or_punctuation")
    focus = frame["data"]["focus"]
    sent = focus["before"] + focus["expression"] + focus["after"]
    return [
        frame["start"] + m.start()
        for m in re.finditer("(?=" + re.escape(surface) + ")", sent)
    ]


def token_bounds(frame):
    focus = frame["data"]["focus"]
    text = focus["before"] + focus["expression"] + focus["after"]
    cursor = 0
    bounds = {}
    for i, token, *_ in frame["data"]["spacy"]["tokens"]:
        pos = text.index(token, cursor)
        cursor = pos + len(token)
        bounds[i] = (frame["start"] + pos, frame["start"] + cursor)
    return bounds


def coordination(frame, subject, obj):
    """Flag a possible coordinated argument. Never multiply the returned pairs."""
    coords = [i for i, _, _, dep, _ in frame["data"]["spacy"]["tokens"] if dep == "cc"]
    bounds = token_bounds(frame)
    return [
        key
        for key, span in (("subject", subject), ("object", obj))
        if any(
            span["start"] < bounds[i][0] and bounds[i][1] < span["end"] for i in coords
        )
    ]


def dependency_distance(frame, surface, occurrences):
    """Distance in the dependency tree, with original token boundaries kept intact."""
    parse = frame["data"]["spacy"]
    bounds = token_bounds(frame)
    adjacent = defaultdict(set)
    for i, _, _, _, parent in parse["tokens"]:
        adjacent[i].add(parent)
        adjacent[parent].add(i)
    queue = deque(parse["focus_ids"])
    distance = dict.fromkeys(queue, 0)
    while queue:
        child = queue.popleft()
        for n in adjacent[child]:
            if n not in distance:
                distance[n] = distance[child] + 1
                queue.append(n)
    result = []
    for x in occurrences:
        candidates = [
            distance[i]
            for i, (a, b) in bounds.items()
            if i in distance and a < x + len(surface) and x < b
        ]
        if not candidates:
            raise ValueError("unresolved_dependency")
        result.append(min(candidates))
    return result


def locate(frame, surface, *, argument=True):
    """When a surface recurs, require an unambiguous local occurrence or flag it."""
    occ = positions(frame, surface)
    if not occ:
        raise ValueError("not_in_sentence")
    a, b = frame["trigger_start"], frame["trigger_end"]
    if argument:
        occ = [start for start in occ if start + len(surface) <= a or start >= b]
    if not occ:
        raise ValueError("overlaps_expression")
    if len(occ) == 1:
        return source_span(surface, occ[0])
    # Reject tied alternatives instead of guessing which occurrence was intended.
    hops = dependency_distance(frame, surface, occ)
    winners = [start for start, dist in zip(occ, hops) if dist == min(hops)]
    if len(winners) != 1:
        raise ValueError("ambiguous")
    return dict(
        source_span(surface, winners[0]),
        alignment="dependency",
        occurrences=occ,
        hops=hops,
    )


def ground(frame, row):
    s = locate(frame, row["subject"])
    o = locate(frame, row["object"])
    if max(s["start"], o["start"]) < min(s["end"], o["end"]):
        raise ValueError("overlapping_entities")
    q = [locate(frame, x, argument=False) for x in dict.fromkeys(row["qualifiers"])]
    return s, o, q


def verify(folder, source, settings, plans, batch):
    content = source.read_bytes()
    if digest(content) != batch["document"]["sha256"]:
        raise ValueError("文档变更")
    original = read_units(source.name, content)
    units = {u.code: u.text for u in original}
    if len(units) != batch["units"]:
        raise ValueError("单元数不一致")
    desired = []
    for plan in plans:
        pattern = open_relations.literal_pattern(
            {"predicates": [plan["card"]["predicate"]]}
        )
        if pattern:
            desired.extend(
                (plan["key"], code, m.start(), m.end())
                for code, text in units.items()
                for m in pattern.finditer(text)
            )
    seen = []
    expected = {}
    for plan in plans:
        expected[plan["key"]] = compiler.payload(
            settings["model"], compiler.AUTHOR, plan["card"], compiler.AUTHOR_FORMAT
        )
    for f in batch["frames"]:
        plan = next(pl for pl in plans if pl["key"] == f["plan"])
        text = units[f["unit"]]
        a, b = f["trigger_start"], f["trigger_end"]
        seen.append((plan["key"], f["unit"], a, b))
        data = f["data"]
        if data["focus"] != {
            "before": text[f["start"] : a],
            "expression": text[a:b],
            "after": text[b : f["end"]],
        }:
            raise ValueError("原文片段不一致")
        if not data["spacy"]["focus_ids"] or not data["spacy"]["tokens"]:
            raise ValueError("缺少句法信息")
        expected[f["id"]] = compiler.payload(
            settings["model"], plan["system"], data, plan["response_format"]
        )
    if seen != desired:
        raise ValueError("谓词覆盖不一致")
    logs = [
        json.loads(line)
        for line in (folder / "requests.jsonl").read_text(encoding="utf8").splitlines()
    ]
    ok = [r for r in logs if "error" not in r]
    if Counter(x["batch"] for x in ok) != Counter(expected.keys()):
        raise ValueError("成功请求与计划不一致")
    for log in ok:
        req = expected[log["batch"]]
        if (
            log["model"] != settings["model"]
            or log["finish"] != "stop"
            or log["status"] != 200
            or not log["thinking"]
            or log["reasoning_effort"] != "xhigh"
            or log["template_effort"] != "xhigh"
            or log["request_sha256"] != digest(store.pack(req).encode())
        ):
            raise ValueError("无法复核请求 " + log["batch"])
    return units, logs


def assemble(folder, source):
    settings, plans = plans_from(folder)
    catalog = settings["catalog"]
    batch = load(folder / "inputs.json")
    units, logs = verify(folder, source, settings, plans, batch)
    lookup = load(folder / "lookup.json")
    plan_map = {p["key"]: p for p in plans}
    graphs = {}
    for layer in ("published", "preview"):
        graphs[layer] = {
            "layer": layer,
            "document": batch["document"],
            "domain": catalog["domain"],
            "published_version": catalog["version"],
            "class_revision": catalog["class_revision"],
            "model": settings["model"],
            "generation": settings["generation"],
            "nodes": [],
            "edges": [],
            "evidence": {},
            "rejected": [],
        }
    indices = {layer: {} for layer in graphs}

    def node(layer, term, rule):
        cid = rule["id"] if rule else None
        node_key = (term, cid)
        if node_key not in indices[layer]:
            graph = graphs[layer]
            choices = lookup[term]
            record = choices[0] if len(choices) == 1 else {}
            binding = record.get("ontology_binding") or {}
            actual = binding.get("class_id") or record.get("type_id")
            n = {
                "id": ("N" if layer == "published" else "T")
                + str(len(graph["nodes"]) + 1),
                "name": term,
                "suggested_class_id": cid,
                "suggested_type": rule["name"] if rule else None,
                "concept": record.get("concept"),
                "ontology_binding": binding or None,
                "type_id": actual
                if actual in catalog["published_mapping"]["ancestors"]
                else None,
            }
            indices[layer][node_key] = n
            graph["nodes"].append(n)
        return indices[layer][node_key]

    sites = []
    for f in batch["frames"]:
        key = f["id"]
        plan = plan_map[f["plan"]]
        card = plan["card"]
        p = card["predicate"]
        layer = "published" if plan["status"] == "published" else "preview"
        graph = graphs[layer]
        answer = load(folder / "answers" / (key + ".json"))
        if not structured.validate(
            answer, plan["response_format"]["json_schema"]["schema"]
        ):
            raise ValueError("结构校验失败 " + key)
        raw = f["data"]["focus"]["expression"]
        trigger = source_span(raw, f["trigger_start"])
        sentence = source_span(units[f["unit"]][f["start"] : f["end"]], f["start"])
        site = {
            "id": key,
            "plan": plan["key"],
            "layer": layer,
            "predicate": p["name"],
            "unit": f["unit"],
            "sentence": sentence,
            "trigger": trigger,
            "location": f["location"],
            "proposed": len(answer["relations"]),
            "accepted": 0,
        }
        sites.append(site)
        accepted = set()
        for i, row in enumerate(answer["relations"], 1):
            try:
                s, o, q = ground(f, row)
                pair = (s["start"], s["end"], o["start"], o["end"], row["stance"])
                if pair in accepted:
                    raise ValueError("duplicate")
            except ValueError as err:
                graph["rejected"].append(
                    {"site": key, "row": i, "reason": str(err), "raw": row}
                )
                continue
            accepted.add(pair)
            sub = node(layer, s["text"], card["subject"])
            obj = node(layer, o["text"], card["object"])
            graph["evidence"][key] = {
                k: site[k] for k in ("unit", "location", "trigger", "sentence", "plan")
            }
            mapping = {"subject": "s", "object": "o", "raw_predicate": raw}
            if layer == "published":
                open_relations.map_predicate(
                    mapping, {"s": sub, "o": obj}, catalog["published_mapping"]
                )
            edge = {
                "id": key + "-" + str(i),
                "source": sub["id"],
                "target": obj["id"],
                "subject": s["text"],
                "object": o["text"],
                "predicate": p["name"],
                "predicate_id": p["id"],
                "property_status": plan["status"],
                "proposal": plan["change_id"],
                "raw_predicate": raw,
                "evidence": key,
                "subject_span": s,
                "object_span": o,
                "qualifiers": q,
                "possible_coordination": coordination(f, s, o),
                "stance": row["stance"],
                "mapping_status": mapping.get("mapping_status", "not_published"),
                "mapped_predicate": mapping.get("ontology_predicate"),
                "review_status": "unreviewed",
            }
            graph["edges"].append(edge)
            site["accepted"] += 1
    return graphs, sites, plans, logs
