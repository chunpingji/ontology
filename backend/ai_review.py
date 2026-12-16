"""Retrieve same-library concepts and adjudicate every possible meaning in context."""

import base64
import logging
import os
from urllib.parse import urlsplit

from fastapi import HTTPException

from .documents import PATENT_FIGURE, digest
from .models import decider_answers, model_client, model_config
from .nlp import exact_writing, surfaces
from .retrieval import hybrid_search
from .store import database, evidence_image_data, now


def pairwise_questions(concepts):
    questions = {
        "occurrence": {
            "type": "choice",
            "instructions": "标记区间本身在该位置是否独立指称一个含义清楚的领域术语？只使用原文和附带证据。",
            "criteria": {
                "clear": "边界完整且语境支持确定的含义。",
                "uncertain": "含义不清、边界截断或证据不足。",
            },
        }
    }
    for record in concepts:
        cid = record["id"]
        questions[cid] = {
            "type": "choice",
            "instructions": f"在这一次标记出现的位置，候选与 {cid}（{record['name']}）是否同义？"
            "逐一核对双方在原文中指称的对象、语义角色、定义、写法、类型及正反例。"
            "同段共现、相关、并列列举和同类型都不能证明同义。类型标签不同不必然异义。"
            "active 为专家确认类型，其他建议和草稿写法仅供参考。类型与指称有矛盾时需复核。相同字面允许有多种含义。",
            "criteria": {
                "yes": "有足够证据，两者在此处指同一概念。",
                "no": "有足够证据，两者所指不同。仅有上下位、组成或用途关系也选此项。",
                "uncertain": "证据不足以确认或排除同义，或截取的边界可疑。",
            },
        }
    return questions


def load_image(lib, path):
    if path == "/api/assets/patent-figure":
        return "image/png", PATENT_FIGURE.read_bytes()
    prefix = f"/api/libraries/{lib}/images/"
    if not path.startswith(prefix):
        raise ValueError("词库中的原图地址无效")
    with database() as con:
        return evidence_image_data(con, lib, path[len(prefix) :])


def decision_state(src, lib, version, records, drafts, ids, image_loader):
    options, images, assets = [], [], []
    for cid in sorted(ids):
        record = records[cid]
        options.append(
            {"version_or_draft": "草稿" if cid in drafts else version, **record}
        )
        evidence = [*record.get("evidence", [])]
        for form in record["forms"]:
            evidence.extend(form.get("evidence", []))
        for ev in evidence:
            if ev["kind"] != "image":
                continue
            path = ev["image"]
            media_type, data = image_loader(lib, path)
            assets.append(
                {
                    "concept": cid,
                    "path": path,
                    "source": ev["source"],
                    "location": ev["location"],
                    "sha256": digest(data),
                    "bytes": len(data),
                }
            )
            images.append(
                f"data:{media_type};base64," + base64.b64encode(data).decode("ascii")
            )
    start, end, text = src["start"], src["end"], src["text"]
    candidate = {
        k: src[k] for k in ("term", "source", "location", "code", "start", "end")
    }
    candidate["marked_text"] = text[:start] + "【" + text[start:end] + "】" + text[end:]
    if "type_context" in src:
        ctx = src["type_context"]
        candidate["type"] = ctx["selected"]["name"] if ctx["selected"] else None
        candidate["type_context"] = {
            **ctx,
            "sources": [
                s
                for s in ctx["sources"]
                if s["status"] in ("active", "pending", "hold")
            ],
        }
    return {
        "candidate": candidate,
        "library": lib,
        "catalog_size": len(records),
        "concepts": options,
        "image_attachments_in_order": assets,
    }, images


def judge_candidate(src, lib, version, records, drafts):
    if not (
        0 <= src["start"] < src["end"] <= len(src["text"])
        and src["text"][src["start"] : src["end"]] == src["term"]
    ):
        raise HTTPException(409, "候选与原文区间不符，请核对原文")
    try:
        ranked = hybrid_search(records, src)["rrf"]
    except Exception as exc:
        logging.getLogger(__name__).exception("AI 审校检索失败")
        raise HTTPException(503, "概念检索失败，请检查向量模型后重试") from exc
    exact = {
        cid
        for cid, record in records.items()
        if any(exact_writing(src["term"], s) for s in surfaces(record))
    }
    ids = list(dict.fromkeys([r["id"] for r in ranked] + sorted(exact)))
    if records and not ids:
        raise HTTPException(
            503, "当前词库已有概念，本次检索未返回可供判断的概念，请重试"
        )
    try:
        state, images = decision_state(
            src, lib, version, records, drafts, ids, load_image
        )
    except (KeyError, OSError, ValueError) as exc:
        raise HTTPException(503, "无法读取待比较概念的原图，请核对证据后重试") from exc
    context = state["candidate"].get("type_context", {})
    questions = pairwise_questions(state["concepts"])
    if context.get("ambiguous") and not context["conflict"]:
        questions["type_choice"] = {
            "type": "choice",
            "instructions": "结合标记原文和各来源类型建议，选择有证据支持且最具体的类型。无法确定则选择 no。",
            "criteria": {
                "no": "没有可靠的具体类型",
                **{r["id"]: r["name"] for r in context["alternatives"]},
            },
        }
    config = model_config()
    host = urlsplit(
        os.getenv("DECIDER_URL", "http://127.0.0.1:8084/v1/decisions")
    ).hostname
    try:
        with model_client(
            trust_env=host not in {"localhost", "127.0.0.1", "::1"}
        ) as client:
            answers = decider_answers(client, config, state, questions, images)
        if any(a.get("type") != "choice" for a in answers.values()):
            raise ValueError("Decider 返回了无效的裁决类型")
    except ValueError as exc:
        raise HTTPException(502, str(exc)) from exc

    comparisons = [
        {
            "id": cid,
            "name": records[cid]["name"],
            "type": records[cid]["type"],
            "semantic_type": records[cid].get("semantic_type"),
            "draft": cid in drafts,
            "exact": cid in exact,
            "decision": answers[cid]["choice"],
        }
        for cid in ids
    ]
    matches = [r["id"] for r in comparisons if r["decision"] == "yes"]
    occurrence = answers["occurrence"]["choice"]
    if (
        occurrence == "uncertain"
        or len(matches) > 1
        or any(r["decision"] == "uncertain" for r in comparisons)
    ):
        action = "hold"
    else:
        action = "alias" if matches else "new"
    conflict = ""
    choice = answers.get("type_choice", {}).get("choice")
    if context.get("conflict"):
        conflict = "来源任务指向多个不同的已生效类型"
    elif action == "alias":
        left = context.get("selected")
        right = records[matches[0]].get("semantic_type")
        if left and right and left["status"] == right["status"] == "active":
            related = left["id"] == right["id"] or any(
                a["id"] == x["id"]
                for x, y in [(left, right), (right, left)]
                for a in y["ancestors"]
            )
            if not related:
                conflict = "同义判断涉及不同的已生效类型，需要确认双方指称"
        if right and right["status"] == "active" and src["term"] in right["negative"]:
            conflict = "该写法命中目标类型的专家反例"
    if conflict:
        action = "hold"
    return {
        "suggested_type_id": choice if choice and choice != "no" else None,
        "type_conflict": conflict,
        "model": config["decider_model"],
        "version": version,
        "created": now(),
        "occurrence": occurrence,
        "comparisons": comparisons,
        "action": action,
        "concept": matches[0] if action == "alias" else None,
    }
