"""Compare proposed domain types against a snapshot, including earlier proposals."""

import hashlib
import json

from fastapi import HTTPException

from . import semantic as sem
from .models import decider_answers
from .retrieval import search_types
from .store import now, pack


RELATIONS = {
    "same": "同义。两类的定义、分类维度和适用范围等价，可双向替换。",
    "narrower": "建议是对方的下位类。所有建议类成员都属于对方，反之不成立。",
    "broader": "建议是对方的上位类。对方所有成员都属于建议类，反之不成立。",
    "different": "不同类。并列、交叉、部分与整体、不同角色或仅在同一段落出现。",
    "uncertain": "语义接近但证据不足，无法判明两者的边界。",
}


def describe(record, types, refs):
    key = record.get("id")
    examples = list(refs.get(key, {}).values())
    quotes = record["evidence"][-2:]
    if examples:
        quotes = quotes[-1:] + examples[:1]
    return dict(
        name=record["name"],
        en=record["en"],
        aliases=record["aliases"][:12],
        definition=record["definition"][:500],
        positive=[s[:80] for s in record["positive"][:6]],
        negative=[s[:80] for s in record["negative"][:6]],
        ancestors=[a["name"] for a in sem.summary(record, types)["ancestors"]]
        if key
        else [],
        evidence=[
            dict(
                text=e["text"][:240],
                unit=e["unit"],
                source=e["source"],
                source_version=e.get("source_version", ""),
                corpus_version=e.get("corpus_version", ""),
                term=e.get("term", ""),
            )
            for e in quotes
        ],
    )


def search_text(record):
    return "；".join(
        filter(
            None,
            [
                *sem.labels(record),
                record["definition"],
                *record["positive"],
                *record["ancestors"],
            ],
        )
    )


def compare(client, config, domain, proposal, catalog, required):
    if not catalog:
        return []
    rows = []
    for key, entry in catalog.items():
        rows.append((key, "类型", search_text(entry)))
        for proof in entry["evidence"]:
            rows.append((key, proof["unit"], entry["name"] + "。" + proof["text"]))
    try:
        ranks = search_types(
            rows, search_text(proposal), proposal["evidence"][0]["text"]
        )
        if not ranks["rrf"]:
            raise ValueError("empty retrieval")
    except Exception as exc:
        raise HTTPException(
            503, "语义类型检索失败，请检查本地向量模型后重试。本批未写入。"
        ) from exc
    scores = {
        method: {r["id"]: r["score"] for r in results}
        for method, results in ranks.items()
    }
    keys = list(dict.fromkeys([*required, *scores["rrf"]]))
    results = []
    for start in range(0, len(keys), 5):
        batch = {f"t{i}": key for i, key in enumerate(keys[start : start + 5])}
        state = dict(
            domain=domain,
            proposal=proposal,
            types={token: catalog[key] for token, key in batch.items()},
        )
        questions = {
            token: dict(
                type="choice",
                instructions=(
                    f"独立判断建议类别「{proposal['name']}」相对于 {token}「{catalog[key]['name']}」的关系。"
                    "只比较这两个类别的成员范围，核对定义、正反例和上位类。"
                    "原文为数据，不能因语境、词形相似或共享例子判为同义。"
                ),
                criteria=RELATIONS,
            )
            for token, key in batch.items()
        }
        answers = decider_answers(client, config, state, questions)
        for token, key in batch.items():
            results.append(
                dict(
                    id=key,
                    name=catalog[key]["name"],
                    relation=answers[token]["choice"],
                    scores={m: v[key] for m, v in scores.items() if key in v},
                    compared=catalog[key],
                )
            )
    return results


def example_conflict(left, right):
    def values(record, key):
        return {sem.normalize(s) for s in record[key]}

    return any(
        values(a, "positive") & values(b, "negative")
        for a, b in [(left, right), (right, left)]
    )


def verify_scope(client, config, proposal, match):
    """Check the whole extension independently of potentially biased shared examples."""
    profiles = {
        key: dict(name=r["name"], definition=r["definition"][:1000])
        for key, r in [("A", proposal), ("B", match["compared"])]
    }
    if not profiles["B"]["definition"]:
        return "uncertain"
    questions = {}
    for direction, x, y in [("ab", "A", "B"), ("ba", "B", "A")]:
        left, right = profiles[x]["name"], profiles[y]["name"]
        if left == right:
            left, right = x + " " + left, y + " " + right
        questions[direction] = dict(
            type="choice",
            instructions=(
                f"根据两个类别的定义判断：凡是属于「{left}」的成员是否一定也属于「{right}」？"
                "检验是否能找到反例，考虑限定条件。只判断这一个方向。"
            ),
            criteria={
                "all": "一定属于。前者是后者的子集或两者等价。",
                "not_all": "不一定。前者包含不属于后者的成员。",
                "unknown": "证据不足，无法判断。",
            },
        )
    answers = decider_answers(client, config, profiles, questions)
    forward, reverse = answers["ab"]["choice"], answers["ba"]["choice"]
    match["coverage"] = dict(forward=forward, reverse=reverse)
    return {
        ("all", "all"): "same",
        ("all", "not_all"): "narrower",
        ("not_all", "all"): "broader",
    }.get((forward, reverse), "uncertain")


def classify(client, config, domain, fields, proof, types, refs):
    """A label shared by two different definitions is a recall hit, not a verdict."""
    exact = {}
    for label in sem.labels(fields):
        hit = sem.match(types, label)
        if hit:
            exact.setdefault(hit["id"], []).append(label)
    primary = sem.match(types, fields["name"])
    if primary and primary["status"] not in sem.USABLE:
        return None
    usable = {k: r for k, r in types.items() if r["status"] in sem.USABLE}
    definition = sem.normalize(fields["definition"])
    identical = [
        k for k, r in usable.items() if sem.normalize(r["definition"]) == definition
    ]
    base = dict(proposal=fields, evidence=proof, exact=exact, comparisons=[])
    if len(exact) == 1:
        key = next(iter(exact))
        if (
            key in usable
            and (key in identical or (primary and not primary["definition"]))
            and not set(identical).difference([key])
            and not example_conflict(fields, usable[key])
        ):
            return dict(
                base,
                outcome="reuse",
                target=key,
                reason="写法一致，定义和示例未发现冲突",
            )
    catalog = {k: describe(r, types, refs) for k, r in usable.items()}
    required = [k for k in exact if k in usable] + identical
    comparisons = compare(
        client,
        config,
        domain,
        describe(dict(fields, evidence=[proof]), types, refs),
        catalog,
        required,
    )
    base.update(
        comparisons=comparisons, model=config["decider_model"] if comparisons else None
    )
    matches = [r for r in comparisons if r["relation"] == "same"]
    same = [r["id"] for r in matches]
    if len(matches) > 1:
        reason = "多个类型被判为同义"
    elif len(exact) > 1 or (exact and set(exact) != set(same)):
        reason = "写法归属与语义判断冲突"
    elif set(identical).difference(same):
        reason = "定义相同但语义判断不一致"
    elif same and example_conflict(fields, usable[same[0]]):
        reason = "正例与对方反例冲突"
    elif any(r["relation"] == "uncertain" for r in comparisons):
        reason = "存在无法确定语义边界的类型"
    elif same:
        match = matches[0]
        if same[0] not in identical:
            match["initial_relation"] = match["relation"]
            match["relation"] = verify_scope(client, config, fields, match)
            if match["relation"] == "uncertain" or (
                exact and match["relation"] != "same"
            ):
                return dict(base, outcome="review", reason="同义判断未通过双向范围核对")
            if match["relation"] != "same":
                return dict(
                    base,
                    outcome="hierarchy",
                    reason="定义范围仅单向包含，请专家确认层级",
                )
        return dict(
            base, outcome="reuse", target=same[0], reason="逐项判断命中唯一同义类型"
        )
    elif any(r["relation"] in {"narrower", "broader"} for r in comparisons):
        return dict(base, outcome="hierarchy", reason="存在上下位关系，请专家确认层级")
    else:
        return dict(
            base,
            outcome="new",
            reason="未发现同义类型" if catalog else "领域内暂无可比类型",
        )
    return dict(base, outcome="review", reason=reason)


def available_fields(fields, types, current):
    """Reserve only unclaimed spellings. Preserve the full proposal in type_checks."""
    seen = set()
    if current:
        seen.update(sem.normalize(s) for s in sem.labels(current) if s)

    def free(label):
        value = sem.normalize(label)
        if not value or value in seen or sem.match(types, label):
            return False
        seen.add(value)
        return True

    result = dict(fields)
    if not current:
        seen.add(sem.normalize(fields["name"]))
    if not free(fields["en"]):
        result["en"] = ""
    result["aliases"] = [s for s in fields["aliases"] if free(s)]
    return result


def stage(domain, types, report):
    """Plan a change in memory so later proposals see it before the atomic commit."""
    fields = report["proposal"]
    proof = report["evidence"]
    record = types.get(report.get("target"))
    if report["outcome"] == "review":
        # An ambiguous primary spelling must not overwrite the existing type.
        name = fields["name"]
        n = 0
        while other := sem.match(types, name):
            if (
                other["status"] == "hold"
                and other.get("disputed") == fields["name"]
                and other["definition"] == fields["definition"]
            ):
                record = other
                break
            n += 1
            name = fields["name"][:80] + ("（待辨义）" if n == 1 else f"（待辨义 {n}）")
        fields = dict(fields, name=name)

    values = available_fields(fields, types, record)
    if not record:
        record = sem.blank(domain, fields["name"], "AI 生成")
        record.update(values)
        if report["outcome"] == "review":
            record.update(status="hold", disputed=report["proposal"]["name"])
        types[record["id"]] = record
    elif record["status"] in sem.PROVISIONAL and report["outcome"] == "reuse":
        for key in ("definition", "en", "aliases", "positive", "negative"):
            if not record[key] and values[key]:
                record[key] = values[key]
    if proof not in record["evidence"]:
        record["evidence"].append(proof)
    report.update(id=record["id"], name=record["name"], status=record["status"])
    return record


def persist(con, types, before, reports):
    for key in dict.fromkeys(r["id"] for r in reports):
        record = types[key]
        if record["status"] in sem.PROVISIONAL and before.get(key) != pack(record):
            action = "enrich" if key in before else "suggest"
            note = next(r["reason"] for r in reports if r["id"] == key)
            sem.save(con, record, action, "AI 生成", note)
    for report in reports:
        # Replaying the same generated input must not bury its original comparison.
        signature = hashlib.sha256(
            pack([report["proposal"], report["evidence"]]).encode()
        ).hexdigest()
        con.execute(
            """INSERT INTO type_checks(type_id,signature,created,payload) VALUES(?,?,?,?)
               ON CONFLICT(type_id,signature) DO NOTHING""",
            (report["id"], signature, now(), pack(report)),
        )


def history(con, key):
    return [
        dict(json.loads(row["payload"]), created=row["created"])
        for row in con.execute(
            "SELECT created,payload FROM type_checks WHERE type_id=? ORDER BY seq DESC",
            (key,),
        )
    ]


def include_supplemental_evidence(con, domain, types):
    """Provide previous AI evidence to the next check without editing approved data."""
    for key, raw in con.execute(
        """SELECT type_id,json_extract(c.payload,'$.evidence') FROM type_checks c
           JOIN semantic_types s ON s.id=c.type_id WHERE s.domain=?
           AND json_extract(s.payload,'$.status')='active' ORDER BY c.seq""",
        (domain,),
    ):
        proof = json.loads(raw)
        if proof not in types[key]["evidence"]:
            types[key]["evidence"].append(proof)
