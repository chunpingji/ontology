"""Integration tests use an isolated database and a local HTTP fixture for the two model contracts."""

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import app
from backend.documents import ROOT, SAMPLE


class ModelFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.calls.append((self.path, data))
        if self.server.fail:
            self.send_error(503)
            return
        if self.path.endswith("chat/completions"):
            inputs = json.loads(data["messages"][1]["content"])
            if isinstance(inputs, dict):
                content = self.server.definition_reply
            else:
                content = {
                    "terms": [
                        {
                            "unit": inputs[0]["id"],
                            "term": "蓝环风阀",
                            "basis": "原文连续名词",
                        },
                        {"unit": inputs[0]["id"], "term": "原文没有的词"},
                    ]
                }
            answer = {
                "choices": [
                    {"message": {"content": json.dumps(content, ensure_ascii=False)}}
                ]
            }
        elif set(data.get("questions", {})) == {"ab", "ba"}:
            answer = {
                "answers": {
                    k: {"choice": v}
                    for k, v in zip(
                        ("ab", "ba"), getattr(self.server, "coverage", ("all", "all"))
                    )
                }
            }
        elif "proposal" in data.get("state", {}):
            if hasattr(self.server, "type_reply"):
                answer = self.server.type_reply(data)
            else:
                answer = {
                    "answers": {k: {"choice": "different"} for k in data["questions"]}
                }
        elif hasattr(self.server, "review_reply") and "occurrence" in data.get(
            "questions", {}
        ):
            answer = self.server.review_reply(data)
        else:
            answer = {
                "answers": {
                    k: {"choice": "accept", "probabilities": {"accept": 0.9}}
                    for k in data["questions"]
                }
            }
        raw = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
        self.server.fail = False
        self.server.calls = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        url = f"http://127.0.0.1:{self.server.server_port}"
        env = patch.dict(
            os.environ,
            {
                "WORKBENCH_DB": str(Path(self.tmp.name) / "test.db"),
                "QWEN4_BASE_URL": url + "/v1",
                "DECIDER_URL": url + "/v1/decisions",
                "DECIDER_PROTOCOL": "native",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        # Keep contract tests independent of the BGE download and model server.
        search = patch(
            "backend.type_dedup.search_types",
            side_effect=lambda rows, *_: {
                "rrf": [
                    {"id": k, "score": 1.0} for k in dict.fromkeys(r[0] for r in rows)
                ]
            },
        )
        self.type_search = search.start()
        self.addCleanup(search.stop)
        self.client = self.enter_client()

    def enter_client(self):
        c = TestClient(app)
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)
        return c

    def publish(self, root="/api/libraries/research"):
        plan = self.client.get(root + "/publish/preview").json()
        self.assertEqual(plan["blockers"], [])
        return self.client.post(
            root + "/publish",
            json={"base": plan["base"], "token": plan["token"], "actor": "测试审校人"},
        )

    library_root = "/api/libraries/research"

    def item(self, candidate, action, **kwargs):
        return dict(
            id=candidate["id"], revision=candidate["revision"], action=action, **kwargs
        )

    def batch(self, *items, discard=False, note="人工复核"):
        url = self.library_root + (
            "/drafts/discard" if discard else "/candidates/batch"
        )
        data = {
            "ids" if discard else "items": list(items),
            "actor": "王老师",
            "note": note,
        }
        preview = self.client.post(url + "/preview", json=data)
        self.assertEqual(preview.status_code, 200, preview.text)
        plan = preview.json()
        self.assertFalse(plan.get("blockers"), plan)
        commit = dict(data, token=plan["token"], base=plan["base"])
        response = self.client.post(url, json=commit)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.post(url, json=commit).json(), response.json())
        return plan

    def selected_plan(self, *ids):
        result = self.client.post(
            self.library_root + "/publish/preview", json={"ids": ids}
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def release_selected(self, *ids):
        plan = self.selected_plan(*ids)
        self.assertFalse(plan["blockers"], plan["blockers"])
        self.assertEqual({d["id"] for d in plan["diffs"]}, set(ids))
        data = dict(
            ids=ids,
            base=plan["base"],
            token=plan["token"],
            actor="王老师",
            note="分批发布",
        )
        url = self.library_root + "/publish"
        reply = self.client.post(url, json=data)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(set(reply.json()["changes"]), set(ids))
        self.assertEqual(reply.json()["remaining"], plan["remaining"])
        self.assertEqual(self.client.post(url, json=data).json(), reply.json())
        return reply.json()["version"]

    def test_selective_publication_new_edit_and_remaining_drafts(self):
        c, root = self.client, self.library_root
        old = c.get(root + "/concepts/C-0107").json()
        change = dict(old, definition="复核后的概念定义", original=old)
        c.put(root + "/drafts/C-0107", json=change).raise_for_status()
        manual = c.post(
            root + "/drafts",
            json=dict(name="新术语", type="剂型", definition="独立草稿"),
        ).json()["id"]
        self.batch(
            self.item(self.ai_candidate("滴剂"), "new"),
            self.item(self.ai_candidate("喷剂"), "new"),
        )
        a, b = self.ai_candidate("滴剂"), self.ai_candidate("喷剂")
        preview = self.selected_plan(a["concept"])
        self.assertEqual([x["id"] for x in preview["items"]], [a["id"]])
        self.assertEqual(preview["remaining"], 3)
        self.assertEqual(len(preview["warnings"]), 1)
        first = self.release_selected(a["concept"])
        self.assertEqual(c.get(root + "/concepts/C-0107").json(), old)
        self.assertEqual(c.get(root + "/concepts/" + manual).status_code, 404)
        self.assertEqual(self.ai_candidate("喷剂")["status"], "draft")
        self.assertEqual(self.ai_candidate("滴剂")["status"], "published")
        self.assertEqual(
            c.get(root + "/versions").json()["items"][0]["changed"], [a["concept"]]
        )
        self.assertEqual(
            c.get(root + "/concepts/" + b["concept"] + "?version=" + first).status_code,
            404,
        )
        self.assertEqual(c.get(root + "/drafts").json()["base"], first)
        second = self.release_selected(manual, "C-0107")
        self.assertEqual(
            c.get(root + "/concepts/C-0107").json()["definition"], change["definition"]
        )
        self.assertEqual(c.get(root + "/concepts/C-0107?version=" + first).json(), old)
        self.assertEqual(c.get(root + "/concepts/" + manual).json()["name"], "新术语")
        self.assertEqual(
            [r["id"] for r in c.get(root + "/versions").json()["draft"]], [b["concept"]]
        )
        self.assertEqual(
            [r["id"] for r in c.get(root + f"/versions/{second}/candidates").json()],
            [a["id"]],
        )
        self.publish().raise_for_status()
        self.assertEqual(c.get(root + "/versions").json()["draft"], [])
        self.assertEqual(self.ai_candidate("喷剂")["status"], "published")
        self.assertEqual(
            c.get(
                root + "/concepts/" + b["concept"] + "?version=" + second
            ).status_code,
            404,
        )

    def test_selective_publication_scope_and_stale_confirmation(self):
        c, root = self.client, self.library_root
        url = root + "/publish"
        base = dict(name="测试", type="剂型", definition="待审定义")
        a, b = [
            c.post(root + "/drafts", json=dict(base, name=name)).json()["id"]
            for name in ["测试甲", "测试乙"]
        ]
        for ids in [[], ["  "], [a, a], None]:
            self.assertEqual(
                c.post(url + "/preview", json={"ids": ids}).status_code, 422
            )
        self.assertEqual(
            c.post(url + "/preview", json={"ids": [a, "unknown"]}).status_code, 409
        )
        self.assertEqual(
            c.post(
                "/api/libraries/quality/publish/preview", json={"ids": [a]}
            ).status_code,
            409,
        )
        plan = self.selected_plan(a)
        body = dict(base=plan["base"], token=plan["token"], actor="测试发布")
        self.assertEqual(
            c.get(url + "/preview", params={"ids": a}).json()["token"], body["token"]
        )
        self.assertNotEqual(c.get(url + "/preview").json()["token"], body["token"])
        for override in [{}, dict(ids=[b]), dict(ids=[a, b])]:
            self.assertEqual(c.post(url, json=dict(body, **override)).status_code, 409)
        self.assertEqual(c.post(url, json=dict(body, ids=[])).status_code, 422)
        c.put(
            root + "/drafts/" + a, json=dict(base, definition="更新后的内容")
        ).raise_for_status()
        self.assertEqual(c.post(url, json=dict(body, ids=[a])).status_code, 409)
        self.assertEqual(c.get(root + "/versions").json()["current"], plan["base"])
        self.assertEqual(len(c.get(root + "/drafts").json()["items"]), 2)
        before = self.selected_plan(b)
        version = self.release_selected(a)
        self.assertEqual(
            c.post(url, json=dict(body, ids=[b], token=before["token"])).status_code,
            409,
        )
        self.assertEqual(c.get(root + "/versions").json()["current"], version)
        self.assertEqual(self.selected_plan(b)["base"], version)

    def test_selective_publication_correction_chain_and_later_cancellation(self):
        c, root = self.client, self.library_root
        self.batch(
            self.item(self.ai_candidate("滴剂"), "alias", concept_id="C-0107"),
            self.item(self.ai_candidate("喷剂"), "alias", concept_id="C-0018"),
            self.item(self.ai_candidate("经皮给药"), "alias", concept_id="C-0029"),
        )
        first = self.publish().json()["version"]
        a, b, d = [self.ai_candidate(t) for t in ("滴剂", "喷剂", "经皮给药")]
        self.batch(
            self.item(a, "alias", concept_id="C-0018"),
            self.item(b, "new"),
            self.item(d, "hold"),
        )
        target = self.ai_candidate("喷剂")["correction"]["concept"]
        unrelated = c.post(
            root + "/drafts",
            json=dict(name="本次可独立发布", type="剂型", definition="无需联合发布"),
        ).json()["id"]
        for one, missing in [
            ("C-0107", {"C-0018", target}),
            (target, {"C-0107", "C-0018"}),
        ]:
            blocked = self.selected_plan(one)
            self.assertTrue(blocked["blockers"])
            self.assertEqual({i["id"] for i in blocked["required"]}, missing)
            body = dict(ids=[one], token=blocked["token"], base=first, actor="专家")
            self.assertEqual(c.post(root + "/publish", json=body).status_code, 409)
        self.assertEqual(c.get(root + "/versions").json()["current"], first)
        self.assertEqual(self.selected_plan(unrelated)["items"], [])
        before = self.ai_candidate("滴剂")
        second = self.release_selected(unrelated)
        self.assertEqual(self.ai_candidate("滴剂")["revision"], before["revision"])
        self.assertEqual(self.ai_candidate("滴剂")["correction"], before["correction"])
        self.assertEqual(
            c.get(root + "/concepts/C-0107").json(),
            c.get(root + "/concepts/C-0107?version=" + first).json(),
        )
        self.assertEqual(c.get(root + "/concepts/" + target).status_code, 404)
        third = self.release_selected("C-0107", "C-0018", target)

        def owner(version, row):
            return c.get(
                root + f"/versions/{version}/candidates",
                params={"candidate": row["id"]},
            ).json()[0]["concept"]

        self.assertEqual((owner(second, a), owner(second, b)), ("C-0107", "C-0018"))
        self.assertEqual((owner(third, a), owner(third, b)), ("C-0018", target))
        self.assertEqual(owner(third, d), "C-0029")
        self.assertEqual(self.ai_candidate("经皮给药")["correction"]["status"], "hold")
        self.batch(self.item(self.ai_candidate("经皮给药"), "cancel"))
        self.assertEqual(c.get(root + "/versions").json()["draft"], [])
        self.batch(self.item(self.ai_candidate("经皮给药"), "exclude"))
        last = self.release_selected("C-0029")
        self.assertIsNone(owner(last, d))
        self.assertEqual(self.ai_candidate("经皮给药")["status"], "excluded")

    def test_selective_publication_keeps_unselected_invalid_draft_out(self):
        from backend.store import database, pack

        c, root = self.client, self.library_root
        a, b = self.ai_candidate("滴剂"), self.ai_candidate("喷剂")
        self.batch(self.item(a, "alias", concept_id="C-0107"), self.item(b, "new"))
        cid = self.ai_candidate("喷剂")["concept"]
        with database(True) as con:
            record = json.loads(
                con.execute(
                    "SELECT payload FROM drafts WHERE concept='C-0107'"
                ).fetchone()[0]
            )
            record["forms"][-1]["evidence"][0]["start"] += 1
            con.execute(
                "UPDATE drafts SET payload=? WHERE concept='C-0107'", (pack(record),)
            )
        blocked = self.selected_plan("C-0107", cid)
        self.assertTrue(blocked["blockers"])
        data = dict(
            ids=["C-0107", cid],
            actor="复核",
            base=blocked["base"],
            token=blocked["token"],
        )
        self.assertEqual(c.post(root + "/publish", json=data).status_code, 409)
        self.assertEqual(self.ai_candidate("喷剂")["status"], "draft")
        self.release_selected(cid)
        self.assertEqual(self.ai_candidate("滴剂")["status"], "draft")
        self.assertTrue(c.get(root + "/publish/preview").json()["blockers"])

    def test_lifecycle_binding_and_publish_guards(self):
        c, root = self.client, self.library_root
        a = self.ai_candidate("滴剂")
        self.batch(self.item(a, "alias", concept_id="C-0107"))
        draft = c.get(root + "/versions").json()["draft"][0]
        bad = dict(
            draft,
            forms=[f for f in draft["forms"] if f["text"] != "滴剂"],
            original=draft,
        )
        self.assertEqual(c.put(root + "/drafts/C-0107", json=bad).status_code, 409)
        self.assertEqual(c.post(root + "/publish").status_code, 422)
        plan = c.get(root + "/publish/preview").json()
        self.assertEqual(len(plan["items"]), 1)
        self.batch(self.item(self.ai_candidate("喷剂"), "new"))
        body = dict(base=plan["base"], token=plan["token"], actor="赵老师")
        self.assertEqual(c.post(root + "/publish", json=body).status_code, 409)
        from backend.store import database, pack

        with database(True) as con:
            draft["forms"][-1]["evidence"][0]["start"] += 1
            con.execute(
                "UPDATE drafts SET payload=? WHERE concept='C-0107'", (pack(draft),)
            )
        plan = c.get(root + "/publish/preview").json()
        self.assertIn("滴剂", str(plan["blockers"]))
        body["token"] = plan["token"]
        self.assertEqual(c.post(root + "/publish", json=body).status_code, 409)
        self.assertEqual(self.ai_candidate("喷剂")["status"], "draft")

    def test_lifecycle_cross_task_and_rollback(self):
        c, root = self.client, self.library_root
        a, b, d = [self.ai_candidate(w) for w in ("经皮给药", "滴剂", "喷剂")]
        self.batch(self.item(a, "new", semantic_type="给药途径"))
        cid = self.ai_candidate("经皮给药")["concept"]
        self.batch(
            self.item(b, "alias", concept_id=cid), self.item(d, "alias", concept_id=cid)
        )
        b = self.ai_candidate("滴剂")
        url = root + "/candidates/batch"
        items = [self.item(b, "new"), self.item(d, "exclude")]
        body = dict(actor="专家", items=items)
        self.assertEqual(c.post(url + "/preview", json=body).status_code, 409)
        self.assertEqual(self.ai_candidate("滴剂")["concept"], cid)
        self.batch(self.item(b, "new", semantic_type="剂型"))
        current = self.ai_candidate("滴剂")
        self.assertNotEqual(current["concept"], cid)
        drafts = {r["id"]: r for r in c.get(root + "/versions").json()["draft"]}
        self.assertEqual([f["text"] for f in drafts[cid]["forms"]], ["喷剂"])
        self.assertEqual(drafts[current["concept"]]["evidence"][0]["start"], b["start"])
        shared = c.get(
            root + "/candidates", params={"candidate": b["id"], "task": "D-020"}
        ).json()["items"]
        self.assertEqual(shared[0]["concept"], current["concept"])
        self.batch(self.item(current, "exclude"))
        self.assertEqual(len(c.get(root + "/drafts").json()["items"]), 1)
        self.batch(self.item(self.ai_candidate("滴剂"), "restore"))
        self.assertEqual(self.ai_candidate("滴剂")["status"], "pending")
        events = c.get(root + "/candidates/" + b["id"] + "/history").json()["items"]
        self.assertEqual(
            [e["action"] for e in events], ["restore", "exclude", "new", "alias"]
        )
        self.assertEqual(events[1]["before"]["concept"], current["concept"])

    def test_lifecycle_published_correction_cancel_and_discard(self):
        c, root = self.client, self.library_root
        self.batch(self.item(self.ai_candidate("滴剂"), "alias", concept_id="C-0107"))
        first = self.publish().json()["version"]
        old = c.get(root + "/concepts/C-0107").json()
        a = self.ai_candidate("滴剂")
        self.batch(self.item(a, "alias", concept_id="C-0018"))
        proposed = self.ai_candidate("滴剂")
        self.assertEqual(
            (
                proposed["status"],
                proposed["concept"],
                proposed["correction"]["concept"],
            ),
            ("published", "C-0107", "C-0018"),
        )
        self.assertEqual(c.get(root + "/concepts/C-0107").json(), old)
        self.assertEqual(
            c.get(root + "/candidates?status=correction").json()["total"], 1
        )
        preview = c.post(
            root + "/drafts/discard/preview", json=dict(ids=["C-0107"], actor="专家")
        ).json()
        self.assertTrue(preview["blockers"])
        self.batch(self.item(proposed, "cancel"))
        self.assertEqual(c.get(root + "/versions").json()["draft"], [])
        self.batch(self.item(self.ai_candidate("滴剂"), "new"))
        new = self.ai_candidate("滴剂")["correction"]["concept"]
        self.batch("C-0107", new, discard=True)
        self.assertIsNone(self.ai_candidate("滴剂")["correction"])
        self.batch(self.item(self.ai_candidate("滴剂"), "alias", concept_id="C-0018"))
        second = self.publish().json()["version"]
        self.assertEqual(self.ai_candidate("滴剂")["concept"], "C-0018")
        self.assertEqual(c.get(root + "/concepts/C-0107?version=" + first).json(), old)
        self.batch(self.item(self.ai_candidate("滴剂"), "hold"))
        third = self.publish().json()["version"]
        for version, concept in [(first, "C-0107"), (second, "C-0018"), (third, None)]:
            records = c.get(
                root + f"/versions/{version}/candidates?candidate=" + a["id"]
            ).json()
            self.assertEqual(records[0]["concept"], concept)
        self.assertEqual(self.ai_candidate("滴剂")["status"], "hold")

    def test_lifecycle_manual_form_and_stale_batch(self):
        c, root = self.client, self.library_root
        new = dict(
            name="手工概念",
            type="剂型",
            definition="单独维护",
            forms=[dict(text="滴剂", language="中文", type="简称")],
        )
        cid = c.post(root + "/drafts", json=new).json()["id"]
        item = self.item(self.ai_candidate("滴剂"), "alias", concept_id=cid)
        body = dict(items=[item], actor="专家")
        plan = c.post(root + "/candidates/batch/preview", json=body).json()
        self.assertEqual(self.ai_candidate("滴剂")["status"], "pending")
        c.post(root + "/drafts", json=dict(new, name="另一草稿")).raise_for_status()
        self.assertEqual(
            c.post(
                root + "/candidates/batch",
                json=dict(body, base=plan["base"], token=plan["token"]),
            ).status_code,
            409,
        )
        self.batch(item)
        self.batch(self.item(self.ai_candidate("滴剂"), "hold"))
        saved = next(
            d for d in c.get(root + "/versions").json()["draft"] if d["id"] == cid
        )
        self.assertEqual(saved["forms"][0]["evidence"], [])
        self.batch(self.item(self.ai_candidate("滴剂"), "alias", concept_id=cid))
        self.batch(cid, discard=True)
        self.assertEqual(self.ai_candidate("滴剂")["status"], "hold")

    def test_lifecycle_same_writing_multiple_occurrences(self):
        from backend.store import database, save_candidate

        c, root = self.client, self.library_root
        first = self.ai_candidate("滴剂")
        pos = first["text"].index("滴剂", first["end"])
        with database(True) as con:
            save_candidate(
                con,
                first["task"],
                "research",
                first["document"],
                "P40",
                pos,
                pos + 2,
                "滴剂",
                "中文",
                0.42,
                "test",
                {},
            )
        hits = c.get(
            root + "/candidates", params={"task": first["task"], "q": "滴剂"}
        ).json()["items"]
        second = next(h for h in hits if h["start"] == pos)
        self.batch(
            *(self.item(h, "alias", concept_id="C-0107") for h in [first, second])
        )
        self.batch(
            self.item(
                c.get(root + "/candidates?candidate=" + first["id"]).json()["items"][0],
                "exclude",
            )
        )
        record = c.get(root + "/versions").json()["draft"][0]
        alias = next(f for f in record["forms"] if f["text"] == "滴剂")
        self.assertEqual([e["start"] for e in alias["evidence"]], [pos])
        self.assertEqual(alias["evidence"][0]["candidate"], second["id"])
        self.publish().raise_for_status()
        published = c.get(root + "/concepts/C-0107").json()
        self.assertEqual(published["forms"], record["forms"])
        row = c.get(root + "/candidates?candidate=" + second["id"]).json()["items"][0]
        self.batch(self.item(row, "exclude"))
        self.assertEqual(c.get(root + "/concepts/C-0107").json(), published)
        self.publish().raise_for_status()
        self.assertNotIn(
            "滴剂",
            [f["text"] for f in c.get(root + "/concepts/C-0107").json()["forms"]],
        )

    def test_lifecycle_legacy_provenance_and_ai_history(self):
        from backend.store import database, pack

        c, root = self.client, self.library_root
        row = self.ai_candidate("滴剂")
        endpoint = root + "/candidates/" + row["id"]
        for exact in [True, False]:
            report = dict(
                model="测试模型",
                created="2026-12-12T10:00:00+00:00",
                action="alias",
                concept="C-0107",
                version="v1.2.0",
                comparisons=[dict(id="C-0107", exact=exact, decision="yes")],
            )
            with patch("backend.api.judge_candidate", return_value=report):
                c.post(endpoint + "/ai-review").raise_for_status()
            draft = c.get(root + "/versions").json()["draft"][0]
            alias = next(f for f in draft["forms"] if f["text"] == "滴剂")
            alias.pop("derived")
            alias["evidence"][0].pop("candidate")
            with database(True) as con:
                con.execute(
                    "UPDATE drafts SET payload=? WHERE concept='C-0107'", (pack(draft),)
                )
            plan = self.batch(self.item(self.ai_candidate("滴剂"), "exclude"))
            drafts = c.get(root + "/versions").json()["draft"]
            self.assertEqual(bool(drafts), exact)
            self.assertEqual(bool(plan["warnings"]), exact)
            if drafts:
                self.batch("C-0107", discard=True)
            self.batch(self.item(self.ai_candidate("滴剂"), "restore"))
        history = c.get(endpoint + "/history").json()["items"]
        self.assertEqual(
            [h["report"]["comparisons"][0]["exact"] for h in history if h["report"]],
            [False, True],
        )
        self.assertEqual(
            len([h for h in history if h["source"] == "ai" and h["report"]]), 2
        )
        self.assertEqual(
            [h["action"] for h in history], ["restore", "exclude", "alias"] * 2
        )

    def test_lifecycle_late_ai_after_restore_and_retry(self):
        c, root = self.client, self.library_root
        a = self.ai_candidate("滴剂")
        path = root + "/candidates/" + a["id"]

        def late(*args):
            self.batch(self.item(a, "exclude"))
            self.batch(self.item(self.ai_candidate("滴剂"), "restore"))
            return dict(model="晚到模型", action="new", concept=None)

        with patch("backend.api.judge_candidate", side_effect=late):
            self.assertEqual(c.post(path + "/ai-review").status_code, 409)
        current = self.ai_candidate("滴剂")
        self.assertEqual(current["status"], "pending")
        body = dict(
            action="new", revision=current["revision"], actor="陈老师", note="核准"
        )
        first = c.post(path + "/review", json=body)
        first.raise_for_status()
        self.assertEqual(c.post(path + "/review", json=body).json(), first.json())
        self.assertEqual(
            c.post(path + "/review", json=dict(body, action="hold")).status_code, 409
        )
        self.assertEqual(len(c.get(path + "/history").json()["items"]), 3)
        self.assertEqual(len(c.get(root + "/versions").json()["draft"]), 1)
        plan = c.get(root + "/publish/preview").json()
        data = dict(actor="管理员", base=plan["base"], token=plan["token"])
        published = c.post(root + "/publish", json=data)
        published.raise_for_status()
        self.assertEqual(c.post(root + "/publish", json=data).json(), published.json())
        self.assertEqual(len(c.get(root + "/versions").json()["items"]), 2)

    def test_lifecycle_queue_conflicts_and_ownership_scope(self):
        c, root = self.client, self.library_root
        a = self.ai_candidate("滴剂")
        url = root + "/candidates/batch/preview"
        hold = self.item(a, "hold")
        self.assertEqual(
            c.post(url, json=dict(actor="专家", items=[hold, hold])).status_code, 422
        )
        self.assertEqual(
            c.post(
                url.replace("research", "quality"),
                json=dict(actor="专家", items=[hold]),
            ).status_code,
            404,
        )
        self.batch(hold)
        retained = self.ai_candidate("滴剂")
        repeat = self.item(retained, "hold")
        self.assertEqual(
            c.post(url, json=dict(actor="专家", items=[repeat], note=" ")).status_code,
            422,
        )
        self.batch(repeat, note="原文含两个不同的剂型，等待专家意见")
        self.batch(self.item(self.ai_candidate("滴剂"), "exclude"))
        self.batch(self.item(self.ai_candidate("滴剂"), "restore"))
        with patch("backend.api.judge_candidate") as judge:
            stale = c.post(
                root
                + "/candidates/"
                + a["id"]
                + "/ai-review?revision="
                + str(a["revision"])
            )
            self.assertEqual(stale.status_code, 409)
            judge.assert_not_called()
        self.assertEqual(self.ai_candidate("滴剂")["status"], "pending")

    def upload(self, kind, files, **params):
        res = self.client.post(
            "/api/libraries/research/tasks",
            data={"name": "验收任务", "kind": kind, **params},
            files=files,
        )
        self.assertEqual(res.status_code, 202, res.text)
        return res.json()["id"]

    def finish(self, key):
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            result = self.client.get("/api/tasks/" + key).json()
            if result["status"] in ("failed", "complete"):
                return result
            time.sleep(0.15)
        self.fail(key + " did not finish")

    def test_protected_discovery_pins_layers_and_blocks_partial_model_results(self):
        from backend import vocabulary
        from backend.store import database

        text = "滴剂由于经济、安全和给药便捷，更是广受兽医和宠物主人的青睐。药动学又称药代动力学。"
        files = [("files", ("说明.txt", text.encode(), "text/plain"))]
        with database() as con:
            layers = vocabulary.pin(con, "vet", "research")
            self.assertEqual(
                {d["id"] for d in layers},
                {"pharma", "veterinary", "pk", "mesh-pk", "thu-med"},
            )
            self.assertNotIn(
                "veterinary", [d["id"] for d in vocabulary.pin(con, "qc", "quality")]
            )
        for name, expected in [
            ("人用药品研发", {"pharma", "human", "pk", "mesh-pk", "thu-med"}),
            ("通用工程", set()),
        ]:
            domain = self.client.post("/api/domains", json={"name": name}).json()["id"]
            with database() as con:
                self.assertEqual(
                    {r["id"] for r in vocabulary.pin(con, domain, None)}, expected
                )
        self.assertEqual(
            self.client.post(
                self.library_root + "/drafts",
                json=dict(name="给药便捷", type="设备", definition="测试草稿。"),
            ).status_code,
            201,
        )

        def propose(units, config):
            return [
                dict(
                    unit=units[0].code,
                    start=text.index(t),
                    end=text.index(t) + len(t),
                    term=t,
                    decision="accept",
                    basis="示例",
                    type="",
                    probabilities={},
                )
                for t in ["药便捷", "给药便捷", "药动学"]
            ]

        def terms(task):
            rows = self.client.get(
                self.library_root + "/candidates",
                params={"task": task, "page_size": 100},
            ).json()["items"]
            return {r["term"]: r for r in rows}

        for mode in ("local", "assisted"):
            with patch("backend.nlp.supplement", side_effect=propose):
                key = self.upload("discovery", files, mode=mode)
                item = self.finish(key)
            self.assertEqual(item["status"], "complete", item["error"])
            self.assertEqual(item["config"]["lexicons"], layers)
            hits = terms(key)
            self.assertIn("给药便捷", hits)
            self.assertEqual(hits["给药便捷"]["start"], text.index("给药"))
            self.assertIn("词表保护", hits["滴剂"]["method"])
            self.assertFalse({"药便捷", "药动学", "药代动力学"} & hits.keys())
        with database(True) as con:
            for d in layers:
                con.execute(
                    "INSERT INTO lexicon_settings VALUES('vet',?,?,1,1,1)",
                    (d["id"], d["edition"]),
                )
            _, old = vocabulary.resolve(con, layers, [])
            self.assertFalse(old)
        again = self.upload("discovery", files)
        self.assertIsNone(self.finish(again)["reused_from"])
        self.assertNotIn("滴剂", terms(again))
        self.assertIn("给药便捷", terms(again))
        self.assertEqual(
            self.finish(self.upload("discovery", files))["reused_from"], again
        )

    def test_published_english_and_aliases_are_protected_and_excluded(self):
        from backend import nlp, vocabulary
        from backend.documents import Unit

        records = [
            dict(
                name="经皮给药",
                en="transdermal administration",
                forms=[dict(text="皮肤给药", language="中文")],
            )
        ]
        entries, suppressed = vocabulary.resolve(None, [], records)
        parsed = nlp.prepare(
            [
                Unit("P0", "段落", "Transdermal administration and skin treatment."),
                Unit("P1", "段落", "经皮给药与皮肤给药。"),
            ],
            entries,
        )
        self.assertEqual(sum(len(doc._.lexicon_matches) for _, doc in parsed), 3)
        hits = nlp.rank_batch({"s": parsed}, records, "cvalues", suppressed)["s"]
        self.assertFalse(
            {v[0].lower() for v in hits.values()}
            & {"transdermal administration", "皮肤给药", "经皮给药", "皮给药"}
        )

    def test_vocabulary_import_rollback_conflicts_and_isolation(self):
        c = self.client
        root = self.library_root + "/lexicons"

        def upload(text, token="", mode="append"):
            return c.post(
                root + "/import",
                data=dict(mode=mode, token=token),
                files={"file": ("词表.tsv", text.encode())},
            )

        first = "写法\t分类\t编码\t首选名\n蓝环风阀\t器械\tC001\t蓝环阀\n滴剂\t剂型\n滴剂\t剂型\n药动学\t学科"
        plan = upload(first).json()
        self.assertEqual(plan["counts"]["duplicate"], 1)
        self.assertEqual(plan["counts"]["published"], 1)
        self.assertEqual(plan["counts"]["overlap"], 1)
        self.assertEqual(upload("防污组件", plan["token"]).status_code, 409)
        v1 = upload(first, plan["token"]).json()["edition"]
        self.assertEqual(upload(first, plan["token"]).status_code, 409)
        other = "蓝环风阀\t分子"
        plan = upload(other).json()
        self.assertEqual(plan["counts"]["conflict"], 1)
        self.assertEqual(upload(other, plan["token"]).status_code, 409)
        plan = upload(other, mode="replace").json()
        self.assertEqual(plan["counts"]["removed"], 2)
        v2 = upload(other, plan["token"], "replace").json()["edition"]
        self.assertNotEqual(v1, v2)
        item = c.get(root).json()["items"][-1]
        url = root + "/" + item["id"]
        self.assertEqual(item["library"], "research")
        raw = f"{url}/editions/{v1}/source"
        self.assertEqual(c.get(raw).content, first.encode())
        self.assertEqual(
            c.get(raw.replace("/research/", "/regulatory/")).status_code, 404
        )
        self.assertEqual(
            c.post(
                root + "/platform",
                data=dict(key=item["id"], source="不允许跨项目更新"),
                files={"file": ("词表.tsv", first.encode())},
            ).status_code,
            422,
        )
        self.assertEqual(
            c.get(url + "/entries", params=dict(q="C001", edition=v1)).json()["items"][
                0
            ][4],
            "蓝环阀",
        )
        self.assertEqual(
            c.get(
                url.replace("libraries/research", "libraries/regulatory") + "/entries"
            ).status_code,
            404,
        )
        change = dict(
            edition=v1, enabled=True, suppress=False, revision=item["revision"]
        )
        self.assertEqual(
            c.post(
                root + "/pharma/settings", json=dict(change, revision=0)
            ).status_code,
            422,
        )
        self.assertEqual(c.post(url + "/settings", json=change).status_code, 200)
        self.assertEqual(c.post(url + "/settings", json=change).status_code, 409)
        job = self.upload(
            "discovery",
            [("files", ("样本.txt", "安装蓝环风阀。".encode(), "text/plain"))],
        )
        self.assertEqual(self.finish(job)["status"], "complete")
        hits = c.get(
            self.library_root + "/candidates", params=dict(task=job, q="蓝环风阀")
        ).json()["items"]
        hit = next(h for h in hits if h["term"] == "蓝环风阀")
        self.assertEqual(hit["advice"]["standards"][0]["code"], "C001")
        self.assertEqual(hit["advice"]["standards"][0]["edition"], v1)
        change.update(enabled=False, revision=change["revision"] + 1)
        self.assertFalse(c.post(url + "/settings", json=change).json()["enabled"])
        self.assertEqual(self.finish(job)["config"]["lexicons"][-1]["edition"], v1)

    def test_standard_six_sources_and_versioned_lookup(self):
        import gzip

        c = self.client
        root = "/api/standards"
        self.assertEqual(len(c.get(root).json()), 6)

        def upload(source, name, data, release="fixture"):
            return c.post(
                root + "/" + source,
                data=dict(release=release),
                files={"file": (name, data)},
            )

        mesh = gzip.compress(
            b"<DescriptorRecordSet><DescriptorRecord><DescriptorUI>D123456</DescriptorUI><DescriptorName><String>Test Heading</String></DescriptorName><ConceptList><Concept><TermList><Term><String>Test Synonym</String></Term></TermList></Concept></ConceptList></DescriptorRecord></DescriptorRecordSet>"
        )
        v = upload("mesh", "desc.gz", mesh).json()
        self.assertEqual(v["entries"], 2)
        self.assertEqual(c.get(root + "/" + v["id"] + "/source").content, mesh)
        self.assertTrue(upload("mesh", "desc.gz", mesh).json()["duplicate"])
        self.assertEqual(upload("mesh", "new.txt", b"test").status_code, 409)
        self.assertEqual(upload("mesh", "broken.gz", b"bad", "bad").status_code, 422)
        match = c.get(root + "/" + v["id"] + "/units?q=synonym").json()["items"][0]
        self.assertEqual(match["location"], "D123456")
        self.assertEqual(
            upload("edqm", "demo.csv", b"term,code,preferred\nTester,123,Test").json()[
                "entries"
            ],
            1,
        )
        self.assertEqual(
            upload("cnterm", "demo.tsv", "术语\t分类\n测试名\t药学".encode()).json()[
                "entries"
            ],
            1,
        )
        for k in ["chp", "cvp"]:
            self.assertEqual(
                upload(k, k + ".txt", (k + " 原文").encode()).json()["units"], 1
            )
        rdf = '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:skos="http://www.w3.org/2004/02/skos/core#"><skos:Concept rdf:about="test:1"><skos:prefLabel xml:lang="zh">示例</skos:prefLabel><skos:altLabel xml:lang="zh">别名</skos:altLabel><skos:prefLabel xml:lang="en">example</skos:prefLabel></skos:Concept></rdf:RDF>'
        self.assertEqual(upload("agrovoc", "a.rdf", rdf.encode()).json()["entries"], 3)
        self.assertTrue(all(i["versions"] for i in c.get(root).json()))
        refs = [
            i
            for i in c.get(self.library_root + "/lexicons").json()["items"]
            if i["layer"] == "standard"
        ]
        self.assertEqual(len(refs), 4)
        self.assertFalse(any(i["enabled"] for i in refs))

    def test_standard_distribution_formats_and_corrupt_inputs(self):
        import io
        from zipfile import ZipFile
        from backend import standards
        from backend.store import database
        from backend.documents import digest

        c = self.client

        def upload(key, name, data):
            return c.post(
                "/api/standards/" + key,
                data=dict(release="test"),
                files={"file": (name, data)},
            )

        fhir = dict(
            resourceType="CodeSystem",
            url="urn:oid:0.4.0.127.0.16.1.1.2.1",
            concept=[
                dict(
                    code="test",
                    display="Example",
                    designation=[dict(language="zh", value="示例")],
                )
            ],
        )
        self.assertEqual(upload("edqm", "edqm.json", b"{}").status_code, 422)
        self.assertEqual(
            upload("edqm", "edqm.json", json.dumps(fhir).encode()).json()["entries"], 2
        )
        self.assertEqual(upload("agrovoc", "test.zip", b"bad").status_code, 422)
        self.assertEqual(upload("chp", "test.pdf", b"bad").status_code, 422)
        f = io.BytesIO()
        base = "http://aims.fao.org/aos/agrovoc/"
        skos = "http://www.w3.org/2008/05/skos-xl#"
        nt = []
        for i, (lang, kind, term) in enumerate(
            [
                ("zh", "prefLabel", "示例"),
                ("zh", "altLabel", "测试"),
                ("en", "prefLabel", "Test"),
            ]
        ):
            label = f"<{base}xl_{lang}_{i}>"
            nt.extend(
                [
                    f"<{base}c_1> <{skos}{kind}> {label} .",
                    f'{label} <{skos}literalForm> "{term}"@{lang} .',
                ]
            )
        with ZipFile(f, "w") as z:
            z.writestr("data.nt", "\n".join(nt).encode())
        item = upload("agrovoc", "test.zip", f.getvalue()).json()
        self.assertEqual((item["units"], item["entries"]), (2, 3))
        url = self.library_root + "/lexicons/std-agrovoc/entries"
        self.assertEqual(
            c.get(url, params={"q": "测试"}).json()["items"][0][-2:],
            [base + "c_1", "示例"],
        )
        with database() as con:
            self.assertEqual(
                con.execute("select count(*) from standard_versions").fetchone()[0], 2
            )
        for entry in standards.manifest():
            path = ROOT / entry["path"]
            if path.exists():
                self.assertEqual(digest(path.read_bytes()), entry["digest"])

    def test_vocabulary_discovery_lease_and_status_projection(self):
        from backend.store import database
        from backend.worker import claim

        with database(True) as con:
            con.execute("""INSERT INTO tasks(id,library,version,kind,name,mode,config,status,created)
                VALUES('D-lease','research','v1.2.0','discovery','测试','local','{"lexicons":[]}','running_v2','')""")
            con.execute(
                "UPDATE tasks SET lease=? WHERE id='D-lease'", (time.time() + 3600,)
            )
            self.assertFalse(
                con.execute(
                    "SELECT id FROM tasks WHERE status='queued' OR (status='running' AND lease<?)",
                    (time.time(),),
                ).fetchall()
            )
        res = self.client.get(self.library_root + "/tasks?status=running").json()
        self.assertEqual(res["items"][0]["status"], "running")
        self.assertEqual(
            self.client.get("/api/tasks/D-lease").json()["status"], "running"
        )
        with patch("backend.worker.time") as clock:
            clock.time.return_value = 10**11
            task = claim("renewal")
        self.assertEqual(task["id"], "D-lease")
        self.assertEqual(task["status"], "running_v2")

    def test_vocabulary_ai_evidence_review_and_repeat(self):
        c = self.client
        root = self.library_root + "/lexicons"
        text = "试用蓝环颗粒和青环颗粒。"
        v = c.post(
            "/api/standards/cvp",
            files={"file": ("示例.txt", text.encode())},
            data={"release": "模拟"},
        ).json()
        self.server.definition_reply = {
            "terms": [
                dict(unit="P0", term=word, category="剂型", quote=text)
                for word in ("蓝环颗粒", "青环颗粒", "幻觉")
            ]
            + [dict(unit="P0", term="试用", quote="试用虚构", category="测试")]
        }
        res = c.post(root + "/extract", json=dict(version=v["id"]))
        self.assertEqual(res.json()["saved"], 2, res.text)
        self.assertEqual(
            c.post(root + "/extract", json=dict(version=v["id"])).json()["saved"], 0
        )
        items = c.get(root + "/proposals").json()["items"]
        self.assertNotIn(
            "project-research", [i["id"] for i in c.get(root).json()["items"]]
        )
        for i in items:
            e = i["evidence"]
            self.assertEqual(text[e["start"] : e["end"]], i["term"])
        review = root + "/proposals/review"
        data = dict(expert="u1", action="approved", ids=[r["id"] for r in items])
        self.assertEqual(c.post(review, json=dict(data, expert="u2")).status_code, 403)
        self.assertEqual(
            c.post(review.replace("research", "quality"), json=data).status_code, 409
        )
        self.assertEqual(
            c.post(review, json=dict(data, ids=data["ids"] + ["bad"])).status_code, 409
        )
        self.assertEqual(c.get(root).json()["proposals"], 2)
        reply = c.post(review, json=data)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(c.post(review, json=data).json(), reply.json())
        self.assertEqual(
            c.post(review, json=dict(data, action="rejected")).status_code, 409
        )
        self.assertEqual(c.get(root + "/project-research/entries").json()["total"], 2)
        self.assertEqual(c.get(root + "/proposals?status=approved").json()["total"], 2)
        self.assertFalse(c.get(root).json()["proposals"])
        cv = c.post(
            "/api/domains/vet/corpus",
            files=[("files", ("指导.txt", "试用白环粉末。".encode(), "text/plain"))],
        ).json()["items"][0]
        self.server.definition_reply = dict(
            terms=[
                dict(unit="P0", term="白环粉末", quote="试用白环粉末", category="制剂")
            ]
        )
        self.assertEqual(
            c.post(
                root.replace("research", "quality") + "/extract",
                json=dict(version=cv["id"]),
            ).status_code,
            422,
        )
        self.assertEqual(
            c.post(root + "/extract", json=dict(version=cv["id"])).json()["saved"], 1
        )
        item = c.get(root + "/proposals").json()["items"][0]
        self.assertEqual(
            c.post(
                review, json=dict(data, action="rejected", ids=[item["id"]])
            ).status_code,
            200,
        )
        self.assertEqual(c.get(root + "/project-research/entries").json()["total"], 2)

    def test_corpus_migration_uses_original_not_historical_task_coordinates(self):
        from backend.store import database, initialize
        from backend.documents import read_units

        c = self.client
        root = "/api/domains/vet/corpus"
        before = c.get(root).json()["items"][0]
        v = before["versions"][0]
        # Simulate an older parser's stale coordinate in a task's evidence store.
        with database(True) as con:
            con.execute(
                "INSERT INTO units VALUES(?,?,?,?)",
                (v["document"], "T99R1C4", "历史位置", "旧缓存"),
            )
            con.execute("DELETE FROM corpus_units")
            con.execute("DELETE FROM migrations WHERE name='corpus-units-v1'")
        initialize()
        initialize()
        after = c.get(root).json()["items"][0]["versions"][0]
        self.assertEqual(after["id"], v["id"])
        self.assertEqual(
            after["unit_count"], len(read_units(SAMPLE.name, SAMPLE.read_bytes()))
        )
        url = f"{root}/{before['id']}/versions/{v['id']}/units"
        self.assertEqual(c.get(url, params={"q": "旧缓存"}).json()["total"], 0)
        with database() as con:
            self.assertEqual(
                con.execute(
                    "SELECT text FROM units WHERE document=? AND code='T99R1C4'",
                    (v["document"],),
                ).fetchone()[0],
                "旧缓存",
            )

    def test_domain_corpus_lifecycle(self):
        c = self.client
        domain = c.post("/api/domains", json={"name": "能源"}).json()["id"]
        root = f"/api/domains/{domain}/corpus"
        self.assertEqual(c.get(root).json()["items"], [])
        raw = "第一行\n\n新能源设备\n储能设备".encode()
        batch = [
            ("files", ("技术资料.txt", raw)),
            ("files", ("副本.txt", raw)),
            ("files", ("技术资料.txt", b"other content")),
        ]
        # A broken upload rolls back the whole batch.
        self.assertEqual(
            c.post(root, files=batch + [("files", ("bad.docx", b"bad"))]).status_code,
            422,
        )
        self.assertEqual(c.get(root).json()["items"], [])
        r = c.post(root, files=batch, data={"category": "标准", "source": "资料库"})
        self.assertEqual(r.status_code, 201, r.text)
        v, copy, other = r.json()["items"]
        self.assertEqual(copy["id"], v["id"])
        self.assertTrue(copy["duplicate"])
        self.assertNotEqual(v["asset"], other["asset"])
        self.assertEqual(len(c.get(root).json()["items"]), 2)
        path = root + "/" + v["asset"]
        url = path + "/versions/" + v["id"]
        match = c.get(url + "/units", params={"q": "P2"}).json()
        self.assertEqual(match["items"][0]["text"], "新能源设备")
        self.assertEqual(
            c.get(url + "/units?page_size=1&page=3").json()["items"][0]["code"], "P3"
        )
        self.assertEqual(c.get(url.replace(domain, "vet") + "/source").status_code, 404)
        self.assertEqual(
            c.post(
                path + "/versions",
                data={"revision": 1},
                files={"file": ("same.txt", raw)},
            ).status_code,
            409,
        )
        v2 = c.post(
            path + "/versions",
            data={"revision": 1, "note": "勘误"},
            files={"file": ("2.txt", b"revision")},
        ).json()
        self.assertEqual(v2["number"], 2)
        body = dict(
            revision=1,
            title="术语标准",
            category="标准",
            source="资料库",
            archived=True,
        )
        self.assertEqual(c.put(path, json=body).status_code, 409)
        self.assertEqual(c.put(path, json=dict(body, revision=2)).status_code, 200)
        self.assertEqual(c.get(url + "/source").content, raw)
        self.assertEqual(c.post(root, files=batch).status_code, 409)
        types = root.replace("/corpus", "/types")
        self.assertEqual(
            c.post(types + "/generate", json={"documents": [v["id"]]}).status_code, 409
        )
        self.assertEqual(len(c.get(types).json()["documents"]), 1)
        c.put(path, json=dict(body, revision=3, archived=False)).raise_for_status()
        self.assertEqual(len(c.get(types).json()["documents"]), 3)
        # Same content in another domain owns an independent version.
        dup = c.post("/api/domains/qc/corpus", files=batch[:1]).json()["items"][0]
        self.assertNotEqual(dup["id"], v["id"])

    def test_shared_corpus_and_library_local_candidates(self):
        c = self.client
        root = "/api/domains/vet/corpus"
        raw = b"The variable speed compressor controls refrigerant flow."
        v = c.post(root, files={"files": ("manual.txt", raw)}).json()["items"][0]
        path = root + "/" + v["asset"]
        url = path + "/versions/" + v["id"]
        form = {"name": "共享语料", "documents": v["id"]}
        self.assertEqual(
            c.post("/api/libraries/quality/tasks", data=form).status_code, 422
        )
        self.assertEqual(
            c.post(
                "/api/domains/qc/types/generate", json={"documents": [v["id"]]}
            ).status_code,
            422,
        )
        candidates, docs, jobs = [], set(), set()
        for lib in ["research", "regulatory"]:
            scope = "/api/libraries/" + lib
            job = c.post(scope + "/tasks", data=form).json()["id"]
            jobs.add(job)
            result = self.finish(job)
            self.assertEqual(result["status"], "complete", result)
            d = result["documents"][0]
            self.assertEqual(d["corpus_version"], v["id"])
            docs.add(d["id"])
            self.assertEqual(
                c.get(scope + "/documents/" + d["id"] + "/source").content, raw
            )
            found = c.get(
                scope + "/candidates", params={"task": job, "page_size": 100}
            ).json()["items"]
            self.assertTrue(found)
            candidates.append({item["id"] for item in found})
        self.assertEqual(len(docs), 2)
        self.assertTrue(candidates[0].isdisjoint(candidates[1]))
        graph = c.post(
            "/api/libraries/regulatory/tasks", data=dict(form, kind="graph")
        ).json()["id"]
        jobs.add(graph)
        self.assertEqual(self.finish(graph)["status"], "complete")
        # The direct task upload reuses this same version, even under another name.
        repeat = self.upload("discovery", [("files", ("copy.txt", raw))])
        jobs.add(repeat)
        self.assertEqual(self.finish(repeat)["documents"][0]["corpus_version"], v["id"])
        refs = c.get(url + "/usage").json()
        self.assertEqual({t["id"] for t in refs["tasks"]}, jobs)
        self.assertEqual(refs["candidates"], sum(map(len, candidates)))
        c.put(
            path, json=dict(revision=1, title="手册", archived=True)
        ).raise_for_status()
        self.assertEqual(
            c.post("/api/libraries/research/tasks", data=form).status_code, 409
        )
        self.assertEqual(
            c.get("/api/tasks/" + graph).json()["documents"][0]["corpus_version"],
            v["id"],
        )
        self.assertEqual(c.get(url + "/source").content, raw)
        self.assertEqual(c.get(url + "/usage").json()["tasks"], refs["tasks"])

    def test_corpus_versioned_type_and_definition_evidence(self):
        c = self.client
        root = "/api/domains/qc/corpus"
        scope = "/api/libraries/quality"
        types = "/api/domains/qc/types"
        text = "差压传感器用于测量两端的压力差。"
        raw = text.encode()
        v = c.post(root, files={"files": ("说明.txt", raw)}).json()["items"][0]
        asset = root + "/" + v["asset"]
        url = asset + "/versions/" + v["id"]
        self.server.definition_reply = {
            "types": [
                dict(
                    name="传感装置",
                    definition="采集信号的装置",
                    unit="1",
                    quote="差压传感器",
                )
            ]
        }
        key = c.post(types + "/generate", json={"documents": [v["id"]]}).json()["ids"][
            0
        ]
        ev = c.get(types + "/" + key).json()["item"]["evidence"][0]
        self.assertEqual(ev["url"], url + "/source")
        self.assertEqual(ev["corpus_version"], v["id"])
        self.server.definition_reply = dict(
            definition="测量两端压力差的传感器。", quote=text, source_id="S1"
        )
        payload = {"name": "差压传感器", "semantic_type": "设备"}
        suggestion = c.post(scope + "/definition-suggestions", json=payload).json()
        self.assertEqual(suggestion["basis"]["url"], ev["url"])
        draft = c.post(
            scope + "/drafts",
            json=dict(
                name=payload["name"],
                type="设备",
                definition=suggestion["definition"],
                definition_suggestion=suggestion["id"],
            ),
        )
        self.assertEqual(draft.status_code, 201, draft.text)
        newest = c.post(
            asset + "/versions",
            data={"revision": 1},
            files={"file": ("修订.txt", b"different")},
        ).json()
        self.assertEqual(
            c.post(scope + "/definition-suggestions", json=payload).status_code, 422
        )
        usage = c.get(url + "/usage").json()
        self.assertEqual(usage["types"][0]["reason"], "生成证据")
        self.assertEqual(usage["concepts"][0]["name"], payload["name"])
        self.assertEqual(usage["tasks"], [])
        fresh = c.get(asset + "/versions/" + newest["id"] + "/usage").json()
        self.assertEqual((fresh["concepts"], fresh["types"]), ([], []))
        self.assertEqual(c.get(ev["url"]).content, raw)

    def test_graph_and_evidence(self):
        c = self.client
        self.assertEqual(
            c.get("/api/libraries/research/concepts", params={"q": "PK"}).json()[
                "total"
            ],
            2,
        )
        page = c.get(
            "/api/libraries/research/candidates", params={"task": "D-021", "page": 2}
        ).json()
        self.assertEqual((page["total"], len(page["items"])), (6, 1))
        self.assertEqual(
            c.get(
                "/api/libraries/research/candidates",
                params={"task": "D-020", "page_size": 1},
            ).json()["total"],
            287,
        )
        source = c.get("/api/libraries/research/documents").json()[0]
        self.assertEqual(
            c.get(
                "/api/libraries/research/documents/" + source["id"] + "/source"
            ).content,
            SAMPLE.read_bytes(),
        )
        create = c.post(
            "/api/libraries/research/tasks",
            data={
                "name": "立项材料",
                "kind": "graph",
                "documents": source["id"],
                "relations": "用于促进",
            },
        )
        self.assertEqual(create.status_code, 202, create.text)
        key = create.json()["id"]
        result = self.finish(key)
        self.assertEqual(result["status"], "complete", result["error"])
        graph = c.get("/api/tasks/" + key + "/graph").json()
        hit = next(
            r
            for r in graph["relations"]
            if r["subject"] == "C-0107"
            and r["object"] == "C-0018"
            and r["evidence"].endswith("/P40")
        )
        mentions = {m["id"]: m for m in graph["mentions"]}
        s, o = mentions[hit["subject_mention"]], mentions[hit["object_mention"]]
        self.assertEqual((s["start"], s["end"], o["start"], o["end"]), (37, 44, 50, 54))
        evidence = graph["evidence"][hit["evidence"]]["text"]
        self.assertEqual(evidence[s["start"] : s["end"]], "透皮吸收促进剂")
        self.assertEqual(
            c.post(
                "/api/libraries/quality/tasks",
                data={"name": "隔离", "documents": source["id"]},
            ).status_code,
            422,
        )

    def test_ontology_mapping_reviews_aliases_inheritance_and_frozen_graphs(self):
        c = self.client
        root = "/api/domains/vet/ontology"
        types = "/api/domains/vet/types"

        def active(name, parent=""):
            t = c.post(
                types,
                json={"name": name, "definition": name + "的定义", "parent": parent},
            ).json()
            res = c.post(
                types + "/" + t["id"] + "/review",
                json={"action": "approve", "expert": "u1", "revision": t["revision"]},
            )
            self.assertEqual(res.status_code, 200, res.text)
            return t["id"]

        agent = active("研究用材料")
        subtype = active("研究用添加物", agent)
        process = active("吸收过程")

        def view():
            return c.get(root + "?library=research").json()

        def change(path, body):
            r = c.post(root + "/" + path, json=body)
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]

        def decide(key, action, actor="u1"):
            return c.post(
                root + "/changes/" + key, json={"action": action, "expert": actor}
            )

        def release(key):
            before = view()["version"]
            self.assertEqual(decide(key, "approve").status_code, 200)
            self.assertEqual(view()["version"], before)
            self.assertEqual(decide(key, "publish").json()["version"], before + 1)
            self.assertEqual(decide(key, "publish").status_code, 409)

        current = view()
        self.assertEqual(current["version"], 0)
        self.assertIn(subtype, [r["id"] for r in current["classes"]])
        binding = {
            "library": "research",
            "library_version": current["library_version"],
            "concept": "C-0107",
            "link": "instance",
            "class_id": subtype,
        }
        for field, value in (
            ("library", "unknown"),
            ("concept", "unknown"),
            ("class_id", "bad"),
            ("library_version", "stale"),
        ):
            self.assertIn(
                c.post(root + "/bindings", json={**binding, field: value}).status_code,
                (409, 422),
            )
        key = change("bindings", binding)
        self.assertEqual(decide(key, "publish").status_code, 409)
        self.assertEqual(decide(key, "approve", "u2").status_code, 403)
        self.assertEqual(
            c.post(
                "/api/domains/qc/ontology/changes/" + key,
                json={"expert": "u1", "action": "approve"},
            ).status_code,
            404,
        )
        self.assertEqual(c.post(root + "/bindings", json=binding).status_code, 409)
        release(key)
        release(
            change(
                "bindings",
                {
                    **binding,
                    "concept": "C-0018",
                    "link": "resource",
                    "class_id": process,
                    "resource_id": "urn:test:absorption",
                },
            )
        )
        pred = {
            "name": "有助于",
            "definition": "主语促进宾语过程",
            "subject_type": agent,
            "object_type": process,
            "zh": ["可改善"],
            "en": ["contributes to", "Contributes to"],
        }
        self.assertEqual(
            c.post(root + "/predicates", json={**pred, "en": ["促使"]}).status_code, 422
        )
        release(change("predicates", pred))
        (pub,) = view()["predicates"]
        self.assertEqual(pub["en"], ["contributes to"])
        self.assertEqual(c.get("/api/domains/qc/ontology").json()["version"], 0)
        files = [
            (
                "files",
                (
                    "双语.txt",
                    "透皮促渗剂可改善经皮吸收。\nPenetration enhancer contributes to transdermal absorption.".encode(),
                ),
            )
        ]

        def run(**kw):
            k = self.upload("graph", files, extraction_mode="ontology", **kw)
            result = self.finish(k)
            self.assertEqual(result["status"], "complete", result)
            return k, c.get("/api/tasks/" + k + "/graph").json()

        task, g = run()
        rs = g["relations"]
        self.assertEqual([r["mapping_language"] for r in rs], ["zh", "en"])
        self.assertEqual({r["ontology_predicate"] for r in rs}, {pub["id"]})
        self.assertEqual({r["subject"] for r in rs}, {"C-0107"})
        self.assertEqual({r["object"] for r in rs}, {"C-0018"})
        self.assertEqual(
            c.get(f"/api/tasks/{task}/graph?extraction_method=ontology").json()[
                "relations"
            ],
            rs,
        )
        nodes = {n["id"]: n for n in g["nodes"]}
        self.assertEqual(
            nodes["C-0018"]["ontology_binding"]["resource_id"], "urn:test:absorption"
        )
        _, off = run(use_bindings="false")
        self.assertEqual(
            {r["mapping_status"] for r in off["relations"]}, {"needs_review"}
        )
        self.assertFalse(any("ontology_binding" in n for n in off["nodes"]))
        self.assertEqual(
            c.post(
                root + "/predicates", json={**pred, "id": pub["id"], "base": 1}
            ).status_code,
            409,
        )
        release(
            change(
                "predicates",
                {**pred, "id": pub["id"], "base": pub["revision"], "enabled": False},
            )
        )
        self.assertEqual(c.get("/api/domains/vet/predicates").json()["predicates"], [])
        self.assertEqual(
            c.post(
                self.library_root + "/tasks",
                data={
                    "kind": "graph",
                    "name": "无可用谓词",
                    "extraction_mode": "ontology",
                },
                files=files,
            ).status_code,
            422,
        )
        release(change("bindings", {**binding, "link": "none", "base": 1}))
        self.assertEqual(c.get(f"/api/tasks/{task}/graph").json(), g)
        self.assertEqual(view()["version"], 5)

    def test_ontology_feedback_and_edits_share_a_publication_sequence(self):
        c = self.client
        root = "/api/domains/vet/ontology"
        pred = {"name": "配伍", "definition": "可以共同使用", "zh": ["混合"]}
        key = c.post(root + "/predicates", json=pred).json()["id"]

        def act(key, action):
            return c.post(
                root + "/changes/" + key, json={"action": action, "expert": "u1"}
            )

        def view():
            return c.get(root).json()

        self.assertEqual(act(key, "approve").status_code, 200)
        self.assertEqual(act(key, "publish").json()["version"], 1)
        first = view()["predicates"][0]
        change = c.post(
            root + "/predicates",
            json={**pred, "id": first["id"], "base": 1, "en": ["combine"]},
        ).json()["id"]
        self.assertEqual(act(change, "approve").status_code, 200)
        task = self.upload(
            "graph",
            [("files", ("建议.txt", "产品甲混配产品乙。".encode()))],
            extraction_mode="open",
        )
        self.assertEqual(self.finish(task)["status"], "complete")
        r = c.get(f"/api/tasks/{task}/graph").json()["relations"][0]
        feedback = c.post(
            f"/api/tasks/{task}/predicate-feedback",
            json={"target": first["id"], "relation": r["id"]},
        ).json()["id"]
        for action in ("approve", "publish"):
            self.assertEqual(
                c.post(
                    "/api/domains/vet/predicate-feedback/" + feedback,
                    json={"action": action, "expert": "u1"},
                ).status_code,
                200,
            )
        self.assertEqual(act(change, "publish").status_code, 409)
        self.assertEqual(act(change, "reject").status_code, 200)
        self.assertEqual(view()["changes"][0]["returned"]["actor"], "u1")
        self.assertEqual(view()["version"], 2)
        self.assertIn("混配", view()["predicates"][0]["zh"])

    def test_open_graph_and_separate_predicate_review(self):
        c = self.client
        files = [("files", ("原料.txt", "产品 A 的成分中包含产品 B。".encode()))]
        url = "/api/domains/vet/predicates"

        def run(**options):
            key = self.upload(
                "graph", files, extraction_mode="open", use_lexicon="false", **options
            )
            task = self.finish(key)
            self.assertEqual(task["status"], "complete", task)
            return key, c.get(f"/api/tasks/{key}/graph").json()

        first, g = run()
        self.assertEqual(g["config"]["ontology_version"], 0)
        (r,) = g["relations"]
        self.assertEqual(g["config"]["pipeline_version"], "6")
        self.assertEqual(g["config"]["open_ie_version"], "3")
        (candidate,) = [row for row in g["relation_candidates"] if row["status"] == "accepted"]
        self.assertEqual(candidate["relation"], r["id"])
        self.assertEqual(candidate["corpus_version"], next(iter(g["documents"].values()))["corpus_version"])
        self.assertEqual([n["name"] for n in g["nodes"]], ["产品 A", "产品 B"])
        self.assertTrue(all(not n["concept"] for n in g["nodes"]))
        self.assertEqual(r["raw_predicate"], "包含")
        self.assertEqual(r["mapping_status"], "unmapped")
        self.assertIsNone(r["ontology_predicate"])
        self.assertEqual(c.get(url).json()["feedback"], [])
        self.assertEqual(
            c.get(
                f"/api/tasks/{first}/graph?extraction_method=open_ie&mapping_status=unmapped&download=true"
            ).json()["relations"],
            [r],
        )
        feedback = f"/api/tasks/{first}/predicate-feedback"
        proposal = {"relation": r["id"], "name": "含有成分"}
        self.assertEqual(c.post(feedback,json=proposal).status_code,422)
        proposal["definition"]="产品所含组成成分"
        self.assertEqual(
            c.post(feedback, json={**proposal, "relation": "none/R1"}).status_code, 404
        )
        key = c.post(feedback, json=proposal).json()["id"]
        self.assertEqual(c.post(feedback, json=proposal).status_code, 409)

        def decide(action, actor="u1", domain="vet"):
            return c.post(
                f"/api/domains/{domain}/predicate-feedback/{key}",
                json={"action": action, "expert": actor, "note": "核查原文"},
            )

        self.assertEqual(decide("publish").status_code, 409)
        self.assertEqual(decide("approve", "u2").status_code, 403)
        self.assertEqual(decide("approve", domain="qc").status_code, 404)
        self.assertEqual(decide("reject").status_code, 200)
        self.assertEqual(decide("publish").status_code, 409)
        key = c.post(feedback, json=proposal).json()["id"]
        self.assertEqual(decide("approve").status_code, 200)
        self.assertEqual(c.get(url).json()["predicates"], [])
        self.assertEqual(decide("publish").json()["version"], 1)
        self.assertEqual(decide("publish").status_code, 409)
        self.assertEqual(c.get("/api/domains/qc/predicates").json()["version"], 0)
        second, latest = run()
        (updated,) = latest["relations"]
        self.assertEqual(updated["ontology_predicate_name"], "含有成分")
        self.assertEqual(updated["ontology_version"], 1)
        self.assertEqual(updated["raw_predicate"], "包含")
        self.assertEqual(updated["mapping_status"], "mapped")
        self.assertEqual(
            c.get(
                f"/api/tasks/{second}/graph", params={"predicate": "含有成分"}
            ).json()["relations"],
            [updated],
        )
        self.assertEqual(c.get(f"/api/tasks/{first}/graph").json(), g)
        _, disabled = run(map_predicates="false")
        self.assertEqual(disabled["relations"][0]["mapping_status"], "unmapped")
        self.assertIsNone(disabled["config"]["ontology_version"])
        self.assertEqual(c.get(url).json()["version"], 1)

        # An expression can be added to an existing predicate without replacing
        # either the predicate ID or the original wording of any document.
        files = [("files", ("配方.txt", "产品 A 的成分中含有产品 B。".encode()))]
        third, before = run()
        (alias,) = before["relations"]
        self.assertEqual(alias["mapping_status"], "unmapped")
        path = f"/api/tasks/{third}/predicate-feedback"
        self.assertEqual(
            c.post(path, json={"relation": alias["id"], "target": "bad"}).status_code,
            422,
        )
        key = c.post(
            path,
            json={"relation": alias["id"], "target": updated["ontology_predicate"]},
        ).json()["id"]
        self.assertEqual(decide("approve").status_code, 200)
        self.assertEqual(decide("publish", "u2").status_code, 403)
        self.assertEqual(c.get(url).json()["version"], 1)
        self.assertEqual(decide("publish").json()["version"], 2)
        _, after = run()
        (mapped,) = after["relations"]
        self.assertEqual(mapped["ontology_predicate"], updated["ontology_predicate"])
        self.assertEqual(mapped["raw_predicate"], "含有")
        self.assertEqual(mapped["ontology_version"], 2)
        self.assertEqual(c.get(f"/api/tasks/{third}/graph").json(), before)
        self.assertEqual(c.get(f"/api/tasks/{second}/graph").json(), latest)

    def test_graph_table_provenance_and_versioned_reuse(self):
        c = self.client
        raw = [("files", (SAMPLE.name, SAMPLE.read_bytes()))]
        key = self.upload("graph", raw)
        task = self.finish(key)
        self.assertEqual(task["status"], "complete", task)
        self.assertEqual(task["config"]["rules_version"], "v2")
        doc = task["documents"][0]["id"]
        url = f"/api/tasks/{key}/graph"
        g = c.get(url, params={"download": True}).json()
        comparison = {
            x["evidence"]: x
            for x in g["table_observations"]
            if x["evidence"].startswith(f"{doc}/T6R")
        }
        self.assertEqual(len(comparison), 42)
        item = comparison[f"{doc}/T6R7C8"]
        self.assertEqual(
            [g["evidence"][k]["text"] for k in item["column_headers"]],
            ["国内上市产品", "G"],
        )
        self.assertEqual(g["evidence"][item["evidence"]]["text"], "×")
        self.assertFalse(any(r["evidence"] in comparison for r in g["relations"]))
        self.assertFalse(any(n["name"] in {"√", "×", "5", "/"} for n in g["nodes"]))
        only = c.get(url, params={"predicate": "用于促进"}).json()
        self.assertNotIn("table_observations", only)
        self.assertNotIn("relation_candidates", only)
        self.assertEqual(len(only["relations"]), 1)
        self.assertNotIn(item["evidence"], only["evidence"])
        self.assertEqual(self.finish(self.upload("graph", raw))["reused_from"], key)

    def test_corpus_retry_model_contract_and_publish(self):
        c = self.client
        files = [("files", ("样本.txt", "管路包含蓝环风阀。".encode(), "text/plain"))]
        en = [
            (
                "files",
                (
                    "sample.txt",
                    b"The variable speed compressor controls refrigerant flow.",
                    "text/plain",
                ),
            )
        ]
        local = self.upload("discovery", files + en)
        self.assertEqual(self.finish(local)["completed"], 2)
        before = c.get(
            "/api/libraries/research/candidates",
            params={"task": local, "page_size": 100},
        ).json()
        self.assertTrue(
            any(
                i["language"] == "英文" and "PyATE" in i["method"]
                for i in before["items"]
            )
        )
        for item in before["items"]:
            self.assertEqual(item["text"][item["start"] : item["end"]], item["term"])
        self.server.fail = True
        key = self.upload("discovery", files, mode="assisted")
        self.assertIn("Qwen4", self.finish(key)["error"])
        r = c.post(
            "/api/libraries/research/drafts",
            json={"name": "新增设备", "type": "设备", "definition": "设备概念。"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        v = self.publish().json()["version"]
        self.assertEqual(v, "v1.2.1")
        self.server.fail = False
        self.assertEqual(c.post("/api/tasks/" + key + "/retry").status_code, 202)
        job = self.finish(key)
        self.assertEqual(
            (job["status"], job["version"]), ("complete", "v1.2.0"), job["error"]
        )
        out = c.get(
            "/api/libraries/research/candidates", params={"task": key, "page_size": 100}
        ).json()["items"]
        term = next(v for v in out if v["term"] == "蓝环风阀")
        self.assertEqual(term["advice"]["decision"], "accept")
        self.assertFalse(any(v["term"] == "原文没有的词" for v in out))
        self.assertTrue(
            any(
                path.endswith("decisions") and "state" in req
                for path, req in self.server.calls
            )
        )
        path = "/api/libraries/research/candidates/" + term["id"] + "/review"
        self.assertEqual(
            c.post(
                path,
                json={
                    "action": "alias",
                    "concept_id": "C-0107",
                    "form_type": "测试写法",
                },
            ).status_code,
            200,
        )
        self.assertEqual(c.post(path, json={"action": "exclude"}).status_code, 409)
        self.assertEqual(
            c.get("/api/libraries/research/concepts", params={"q": "蓝环风阀"}).json()[
                "total"
            ],
            0,
        )
        self.publish()
        alias = c.get(
            "/api/libraries/research/concepts", params={"q": "蓝环风阀"}
        ).json()["items"][0]["forms"][-1]
        self.assertEqual(alias["evidence"][0]["document"], term["document"])
        self.assertEqual(
            c.get(
                "/api/libraries/research/concepts",
                params={"version": v, "q": "蓝环风阀"},
            ).json()["total"],
            0,
        )
        self.assertEqual(
            len(
                c.get(
                    "/api/libraries/research/diff",
                    params={"base": v, "target": "v1.2.2"},
                ).json()
            ),
            1,
        )
        snap = c.get("/api/libraries/research/versions/v1.2.2/export")
        self.assertTrue(
            all(
                json.loads(line)["version"] == "v1.2.2"
                for line in snap.text.splitlines()
            )
        )

    def test_duplicate_batch_and_scoped_retry(self):
        c = self.client
        sample = (
            "files",
            (
                "a.txt",
                "采用透皮吸收促进剂来促进药物的经皮吸收。".encode(),
                "text/plain",
            ),
        )
        key = self.upload("graph", [sample])
        self.assertEqual(self.finish(key)["status"], "complete")
        again = self.upload("graph", [sample])
        self.assertEqual(self.finish(again)["reused_from"], key)
        graph = c.get(
            "/api/tasks/" + again + "/graph",
            params={"concept": "C-0107", "predicate": "用于促进"},
        ).json()
        self.assertEqual(len(graph["relations"]), 1)
        rid = graph["relations"][0]["id"]
        linked = c.get("/api/tasks/" + again + "/relations/" + rid).json()
        self.assertEqual(linked["relation"]["object"], "C-0018")
        restricted = self.upload("graph", [sample], entity_types="辅料")
        self.assertIsNone(self.finish(restricted)["reused_from"])
        self.assertFalse(
            c.get("/api/tasks/" + restricted + "/graph").json()["relations"]
        )
        bad = (
            "files",
            ("broken.docx", b"not-a-word-document", "application/octet-stream"),
        )
        partial = self.upload("graph", [sample, bad])
        result = self.finish(partial)
        self.assertEqual((result["completed"], result["status"]), (1, "failed"))
        done = next(f["id"] for f in result["documents"] if f["status"] == "complete")
        failed = next(f["id"] for f in result["documents"] if f["status"] == "failed")
        self.assertEqual(
            c.post(
                "/api/tasks/" + partial + "/retry", json={"documents": [done]}
            ).status_code,
            422,
        )
        self.assertEqual(
            c.post(
                "/api/tasks/" + partial + "/retry", json={"documents": [failed]}
            ).status_code,
            202,
        )
        self.assertEqual(self.finish(partial)["completed"], 1)

    def test_writing_language_and_versioned_evidence(self):
        c = self.client
        root = "/api/libraries/research"
        query = {"q": "PK", "exact": True, "language": "en"}
        senses = c.get(root + "/concepts", params=query).json()["items"]
        self.assertEqual({s["id"] for s in senses}, {"C-0029", "C-0031"})
        self.assertEqual(
            c.get(root + "/concepts", params=dict(query, language="zh")).json()[
                "total"
            ],
            0,
        )
        self.assertEqual(
            c.get(root + "/concepts", params=dict(query, q="P")).json()["total"], 0
        )
        path = root + "/drafts/C-0029/evidence"
        detail = root + "/concepts/C-0029/form"
        data = {
            "version": "v1.2.0",
            "writing": "PK",
            "kind": "text",
            "excerpt": "📄 PK 与第二处 PK",
            "occurrence": 2,
            "source": "研究笔记",
            "source_version": "修订 2",
            "location": "第 3 页",
        }
        self.assertEqual(c.post(path, data=dict(data, occurrence=3)).status_code, 422)
        self.assertEqual(
            c.post(path, data=dict(data, url="javascript:bad")).status_code, 422
        )
        self.assertEqual(c.post(path, data=data).status_code, 200)
        self.assertEqual(c.post(path, data=data).status_code, 200)
        image = (ROOT / "design/evidence/cn101590028b-fig2.png").read_bytes()
        picture = dict(data, kind="image", excerpt="图例", location="图 3")
        self.assertEqual(
            c.post(
                path,
                data=picture,
                files={"image": ("bad.png", b"invalid", "image/png")},
            ).status_code,
            422,
        )
        stored = c.post(
            path, data=picture, files={"image": ("figure.png", image, "image/png")}
        )
        self.assertEqual(stored.status_code, 200, stored.text)
        image_url = stored.json()["evidence"]["image"]
        self.assertEqual(c.get(image_url).content, image)
        self.assertEqual(
            c.get(image_url.replace("/research/", "/quality/")).status_code, 404
        )
        self.assertEqual(
            c.get(detail, params={"writing": "PK"}).json()["form"]["evidence"], []
        )
        latest = self.publish(root).json()["version"]
        result = c.get(detail, params={"writing": "PK", "version": latest}).json()
        text_ev, image_ev = result["form"]["evidence"]
        self.assertEqual(text_ev["start"], data["excerpt"].rindex("PK"))
        self.assertEqual(text_ev["text"][text_ev["start"] : text_ev["end"]], "PK")
        self.assertEqual(image_ev["source_version"], "修订 2")
        self.assertEqual(
            c.get(detail, params={"writing": "PK", "version": "v1.2.0"}).json()["form"][
                "evidence"
            ],
            [],
        )
        self.assertEqual(
            c.get(detail.replace("C-0029", "C-0031"), params={"writing": "PK"}).json()[
                "form"
            ]["evidence"],
            [],
        )
        self.assertEqual(c.post(path, data=data).status_code, 409)

    def ai_candidate(self, word):
        items = self.client.get(
            "/api/libraries/research/candidates", params={"q": word, "page_size": 100}
        ).json()["items"]
        return next(c for c in items if c["term"] == word and c["code"] == "P40")

    def review_answers(self, data, choices):
        return {
            "answers": {
                key: {
                    "type": "choice",
                    "choice": choices.get(
                        key, "clear" if key == "occurrence" else "no"
                    ),
                }
                for key in data["questions"]
            }
        }

    @patch("backend.ai_review.hybrid_search", return_value={"rrf": [{"id": "C-0018"}]})
    def test_ai_review_exact_evidence_and_replay(self, _search):
        term = self.ai_candidate("透皮吸收促进剂")
        path = "/api/libraries/research/candidates/" + term["id"] + "/ai-review"
        self.server.review_reply = lambda data: self.review_answers(
            data, {"C-0107": "yes"}
        )
        saved = self.client.post(path)
        self.assertEqual(saved.status_code, 200, saved.text)
        report = saved.json()["ai_review"]
        self.assertEqual(
            (report["action"], saved.json()["concept"]), ("alias", "C-0107")
        )
        self.assertEqual(
            [c["id"] for c in report["comparisons"] if c["exact"]], ["C-0107"]
        )
        _, request = self.server.calls[-1]
        self.assertIn(
            "【透皮吸收促进剂】", request["state"]["candidate"]["marked_text"]
        )
        self.assertTrue(request["images"][0].startswith("data:image/png;base64,"))
        self.assertIn(
            "第 12 页", request["state"]["image_attachments_in_order"][0]["location"]
        )
        self.assertEqual(self.client.post(path).json(), saved.json())
        self.assertEqual(len(self.server.calls), 1)
        self.assertEqual(self.ai_candidate("透皮吸收促进剂")["ai_review"], report)
        self.assertEqual(
            self.client.post(path.replace("research", "quality")).status_code, 404
        )

    @patch(
        "backend.ai_review.hybrid_search",
        return_value={"rrf": [{"id": "C-0018"}, {"id": "C-0107"}]},
    )
    def test_ai_review_incomplete_answers_failure_and_hold(self, search):
        term = self.ai_candidate("经皮给药")
        path = "/api/libraries/research/candidates/" + term["id"] + "/ai-review"
        self.server.review_reply = lambda data: {
            "answers": {"occurrence": {"type": "choice", "choice": "clear"}}
        }
        self.assertEqual(self.client.post(path).status_code, 502)
        self.server.review_reply = lambda data: self.review_answers(
            data, {"C-0107": "REG-001"}
        )
        self.assertEqual(self.client.post(path).status_code, 502)
        self.server.fail = True
        self.assertEqual(self.client.post(path).status_code, 502)
        self.server.fail = False
        with patch("backend.ai_review.hybrid_search", return_value={"rrf": []}):
            self.assertEqual(self.client.post(path).status_code, 503)
        unchanged = self.ai_candidate("经皮给药")
        self.assertEqual(
            (unchanged["status"], unchanged["ai_review"]), ("pending", None)
        )
        self.server.review_reply = lambda data: self.review_answers(
            data, {"C-0018": "yes", "C-0107": "yes"}
        )
        saved = self.client.post(path).json()
        self.assertEqual(
            (saved["status"], saved["ai_review"]["action"], saved["concept"]),
            ("hold", "hold", None),
        )
        self.assertEqual(
            self.client.get("/api/libraries/research/versions").json()["draft"], []
        )
        self.assertEqual(
            self.client.post(
                path.removesuffix("ai-review") + "review", json={"action": "new"}
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post(path).status_code, 409)

    @patch("backend.ai_review.hybrid_search", return_value={"rrf": [{"id": "C-0018"}]})
    def test_ai_review_rechecks_concurrent_draft(self, _search):
        term = self.ai_candidate("滴剂")
        path = "/api/libraries/research/candidates/" + term["id"] + "/ai-review"
        created = []

        def reply(data):
            if not created:
                draft = self.client.post(
                    "/api/libraries/research/drafts",
                    json={
                        "name": "滴剂",
                        "type": "剂型",
                        "definition": "滴剂",
                        "forms": [],
                    },
                )
                self.assertEqual(draft.status_code, 201, draft.text)
                created.append(draft.json()["id"])
            return self.review_answers(data, {created[0]: "yes"})

        self.server.review_reply = reply
        saved = self.client.post(path)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(
            (saved.json()["ai_review"]["action"], saved.json()["concept"]),
            ("alias", created[0]),
        )
        self.assertEqual(len(self.server.calls), 2)
        self.assertEqual(
            len(self.client.get("/api/libraries/research/versions").json()["draft"]), 1
        )

    @patch("backend.ai_review.hybrid_search", return_value={"rrf": [{"id": "C-0018"}]})
    def test_ai_review_includes_all_exact_draft_forms(self, _search):
        term = self.ai_candidate("经皮给药")
        ids = []
        for name in ("第一义项", "第二义项"):
            reply = self.client.post(
                "/api/libraries/research/drafts",
                json={
                    "name": name,
                    "definition": name,
                    "type": "术语",
                    "forms": [
                        {"text": term["term"], "language": "中文", "type": "同义词"}
                    ],
                },
            )
            self.assertEqual(reply.status_code, 201, reply.text)
            ids.append(reply.json()["id"])
        self.server.review_reply = lambda data: self.review_answers(
            data, {ids[0]: "yes", ids[1]: "uncertain"}
        )
        saved = self.client.post(
            "/api/libraries/research/candidates/" + term["id"] + "/ai-review"
        ).json()
        self.assertEqual(saved["status"], "hold")
        self.assertEqual(
            {
                c["id"]
                for c in saved["ai_review"]["comparisons"]
                if c["exact"] and c["draft"]
            },
            set(ids),
        )

    @patch("backend.ai_review.hybrid_search", return_value={"rrf": [{"id": "C-0018"}]})
    def test_ai_review_preserves_concurrent_manual_decision(self, _search):
        term = self.ai_candidate("经皮给药")
        path = "/api/libraries/research/candidates/" + term["id"]

        def reply(data):
            manual = self.client.post(path + "/review", json={"action": "exclude"})
            self.assertEqual(manual.status_code, 200)
            return self.review_answers(data, {})

        self.server.review_reply = reply
        self.assertEqual(self.client.post(path + "/ai-review").status_code, 409)
        after = self.ai_candidate("经皮给药")
        self.assertEqual((after["status"], after["ai_review"]), ("excluded", None))
        self.assertEqual(
            self.client.get("/api/libraries/research/versions").json()["draft"], []
        )

    def test_review_defaults_definition_to_original_candidate(self):
        root = "/api/libraries/research"
        candidate = self.client.get(
            root + "/candidates", params={"task": "D-021", "q": "经皮给药"}
        ).json()["items"][0]
        path = root + "/candidates/" + candidate["id"] + "/review"
        review = {"action": "new", "name": "经皮给药途径"}
        self.assertEqual(
            self.client.post(path, json=dict(review, definition=" ")).status_code, 422
        )
        saved = self.client.post(path, json=review)
        self.assertEqual(saved.status_code, 200, saved.text)
        draft = self.client.get(root + "/versions").json()["draft"][0]
        self.assertEqual(draft["id"], saved.json()["concept"])
        self.assertEqual(draft["name"], review["name"])
        self.assertEqual(draft["definition"], candidate["term"])
        self.assertNotIn("definition_origin", draft)

    def test_contextual_definition_review_and_publication(self):
        c, root = self.client, "/api/libraries/research"
        term = c.get(
            root + "/candidates", params={"q": "经皮给药", "task": "D-021"}
        ).json()["items"][0]
        path = root + "/definition-suggestions"
        body = {
            "name": "经皮给药",
            "semantic_type": "给药途径",
            "candidate": term["id"],
        }
        self.server.definition_reply = {
            "definition": "通过皮肤给药的方式。",
            "source_id": "S1",
            "quote": "采用透皮吸收促进剂来促进药物的经皮吸收",
        }
        self.assertEqual(
            c.post(path.replace("research", "quality"), json=body).status_code, 404
        )
        r = c.post(path, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        suggestion = r.json()
        src = suggestion["basis"]
        self.assertEqual(src["unit"], "P40")
        self.assertEqual(src["quote"], term["text"][src["start"] : src["end"]])
        self.assertEqual(src["document"], term["document"])
        self.assertEqual(c.get(root + "/versions").json()["draft"], [])
        review = root + "/candidates/" + term["id"] + "/review"
        save = {
            "action": "new",
            "definition_suggestion": suggestion["id"],
            "semantic_type": "给药途径",
        }
        self.assertEqual(c.post(review, json=save).status_code, 422)
        save["definition"] = "以皮肤为给药途径。"
        self.assertEqual(
            c.post(review, json=dict(save, name="另一义项")).status_code, 422
        )
        self.assertEqual(
            c.post(
                root + "/drafts",
                json={
                    "name": body["name"],
                    "definition": save["definition"],
                    "type": "给药途径",
                    "definition_suggestion": suggestion["id"],
                },
            ).status_code,
            422,
        )
        r = c.post(review, json=save)
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["concept"]
        self.publish(root).raise_for_status()
        record = c.get(root + "/concepts/" + cid).json()
        self.assertEqual(record["definition"], save["definition"])
        self.assertEqual(
            record["definition_origin"]["definition"], suggestion["definition"]
        )
        self.assertEqual(record["definition_origin"]["basis"], src)
        self.assertEqual(
            c.get(root + "/concepts/" + cid, params={"version": "v1.2.0"}).status_code,
            404,
        )

    def test_manual_definition_context_and_model_failures(self):
        c, root = self.client, "/api/libraries/quality"
        path = root + "/definition-suggestions"
        body = {"name": "差压传感器", "semantic_type": "设备"}
        self.assertEqual(c.post(path, json=body).status_code, 422)
        self.assertFalse(self.server.calls)
        body["context"] = "📄 差压传感器用于测量两端的压力差。"
        proper = {
            "definition": "测量两端压力差的传感器。",
            "quote": "差压传感器用于测量两端的压力差",
            "source_id": "S1",
        }
        for reply, status in [
            ({"definition": ""}, 422),
            (dict(proper, quote="不存在的引文"), 502),
            (dict(proper, source_id="S9"), 502),
        ]:
            self.server.definition_reply = reply
            self.assertEqual(c.post(path, json=body).status_code, status)
        self.server.fail = True
        self.assertEqual(c.post(path, json=body).status_code, 502)
        self.server.fail = False
        self.server.definition_reply = proper
        suggestion = c.post(path, json=body).json()
        self.assertEqual(suggestion["basis"]["start"], 2)
        draft = {
            "name": body["name"],
            "type": "设备",
            "definition": suggestion["definition"],
            "definition_suggestion": suggestion["id"],
        }
        self.assertEqual(
            c.post("/api/libraries/research/drafts", json=draft).status_code, 422
        )
        saved = c.post(root + "/drafts", json=draft)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(
            saved.json()["definition_origin"]["basis"]["source"], "手工提供的参考原文"
        )
        self.server.definition_reply = {
            "definition": "用于促进药物经皮吸收的辅料。",
            "source_id": "S1",
            "quote": "采用透皮吸收促进剂来促进药物的经皮吸收",
        }
        inferred = c.post(
            "/api/libraries/research/definition-suggestions",
            json={"name": "透皮吸收促进剂", "semantic_type": "辅料"},
        )
        self.assertEqual(inferred.status_code, 200, inferred.text)
        self.assertEqual(inferred.json()["basis"]["unit"], "P40")

    def test_domain_type_lifecycle_and_scope(self):
        c = self.client
        root = "/api/domains/vet/types"
        proposed = dict(
            name="传感器",
            en="Sensor",
            definition="将物理量转换为可测信号的设备。",
            aliases=["感测器"],
        )
        item = c.post(root, json=proposed).json()
        key = item["id"]
        path = f"{root}/{key}/review"
        self.assertEqual(item["status"], "pending")
        self.assertEqual(c.post(root, json={"name": "sensor"}).status_code, 409)
        self.assertEqual(c.get("/api/domains/qc/types/" + key).status_code, 404)
        self.assertEqual(
            c.post(
                path, json=dict(action="approve", revision=1, expert="u2")
            ).status_code,
            403,
        )

        def review(action, rev, status=200, **kwargs):
            res = c.post(
                path, json=dict(action=action, revision=rev, expert="u1", **kwargs)
            )
            self.assertEqual(res.status_code, status, res.text)
            return res.json()

        self.assertEqual(review("hold", 1)["status"], "hold")
        review("approve", 2, 409)
        review("resume", 2)
        review("reject", 3)
        review("resume", 4)
        review("approve", 5)
        review("disable", 5, 409)
        self.assertEqual(review("disable", 6)["status"], "disabled")
        library = "/api/libraries/regulatory"
        body = {"name": "声波探头", "definition": "测量声波的部件", "type": "感测器"}
        self.assertEqual(c.post(library + "/drafts", json=body).status_code, 422)
        review("restore", 7)
        draft = c.post(library + "/drafts", json=body).json()
        self.assertEqual((draft["type"], draft["type_id"]), ("传感器", key))
        self.assertEqual(
            c.get(root + "/" + key).json()["concepts"][0]["id"], draft["id"]
        )
        vs = self.publish(library).json()["version"]
        sub = c.post(
            root,
            json=dict(name="温度传感器", parent=key, definition="用于测温的传感器。"),
        ).json()
        self.assertEqual(
            c.post(
                root + "/" + sub["id"] + "/review",
                json=dict(action="approve", revision=1, expert="u1"),
            ).status_code,
            200,
        )
        review("edit", 8, 422, fields=dict(proposed, parent=sub["id"]))
        review("merge", 8, 422, target=sub["id"])
        review("disable", 8, 409)
        other = c.post(
            root, json=dict(name="换能器", definition="转换信号的元件。")
        ).json()
        c.post(
            root + "/" + other["id"] + "/review",
            json=dict(action="approve", revision=1, expert="u1"),
        )
        review("merge", 8, target=other["id"])
        self.assertEqual(
            c.get(root + "/" + sub["id"]).json()["item"]["parent"], other["id"]
        )
        self.assertEqual(
            c.post(library + "/drafts", json=body).json()["type_id"], other["id"]
        )
        self.assertEqual(
            c.get(library + "/concepts/" + draft["id"] + "?version=" + vs).json()[
                "type_id"
            ],
            key,
        )
        self.assertEqual(
            c.get(root + "/history?page_size=1").json()["items"][0]["action"], "merge"
        )

    def test_type_origin_and_batch_delete_keep_history(self):
        c, root = self.client, "/api/domains/vet/types"
        manual = c.post(root, json={"name": "温控装置", "aliases": ["控温器"]}).json()
        held = c.post(
            root + "/" + manual["id"] + "/review",
            json=dict(action="hold", expert="u1", revision=1),
        ).json()
        listing = c.get(root, params={"origin": "人工建议"}).json()["items"]
        self.assertIn(held["id"], {r["id"] for r in listing})
        self.assertTrue(all(r["origin"] == "人工建议" for r in listing))
        self.assertEqual(
            c.get(root, params={"origin": "不存在的来源"}).json()["items"], []
        )
        historical = next(
            r
            for r in c.get(root).json()["items"]
            if r["candidates"] and r["status"] == "pending"
        )
        occurrence = c.get(root + "/" + historical["id"]).json()["occurrences"][0]
        task = occurrence["tasks"][0]
        candidate_path = "/api/libraries/research/candidates"
        params = {"q": occurrence["term"], "task": task, "page_size": 100}

        def source():
            return next(
                r
                for r in c.get(candidate_path, params=params).json()["items"]
                if r["id"] == occurrence["candidate"]
            )

        original = source()
        ids = [held["id"], historical["id"]]
        body = dict(
            expert="u1",
            items=[
                {"id": r["id"], "revision": r["revision"]} for r in [held, historical]
            ],
            note="清理重复建议",
        )
        reply = c.post(root + "/batch-delete", json=body)
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()["deleted"], ids)
        for url in (root, "/api/libraries/research/types"):
            self.assertFalse(set(ids) & {r["id"] for r in c.get(url).json()["items"]})
        for key in ids:
            self.assertEqual(c.get(root + "/" + key).status_code, 404)
        history = c.get(root + "/history?page_size=2").json()["items"]
        self.assertEqual({e["type_id"] for e in history}, set(ids))
        for e in history:
            self.assertEqual(
                (e["action"], e["snapshot"]["status"], e["note"]),
                ("delete", "deleted", "清理重复建议"),
            )
        after = source()
        for key in ("status", "text", "advice"):
            self.assertEqual(after[key], original[key])
        self.assertNotIn(
            historical["id"], [s["id"] for s in after["type_context"]["sources"]]
        )
        self.assertEqual(c.post(root + "/batch-delete", json=body).status_code, 409)
        recreated = c.post(root, json={"name": "控温器"})
        self.assertEqual(recreated.status_code, 201, recreated.text)
        self.assertNotEqual(recreated.json()["id"], held["id"])

    def test_type_batch_delete_is_scoped_and_atomic(self):
        c, root = self.client, "/api/domains/vet/types"
        endpoint = root + "/batch-delete"

        def make(name, domain="vet"):
            return c.post(
                f"/api/domains/{domain}/types",
                json=dict(name=name, definition="测试分类"),
            ).json()["id"]

        a = make("候选甲")
        b = make("候选乙")
        foreign = make("其他领域", "qc")

        def run(rows, status, expert="u1"):
            result = c.post(
                endpoint,
                json=dict(
                    items=[dict(id=k, revision=v) for k, v in rows], expert=expert
                ),
            )
            self.assertEqual(result.status_code, status, result.text)
            self.assertEqual(c.get(root + "/" + a).json()["item"]["revision"], 1)

        run([], 422)
        run([(a, 1), (a, 1)], 422)
        run([(a, 1)], 403, "u2")
        run([(a, 1), (foreign, 1)], 409)
        run([(a, 1), ("ST-missing", 1)], 409)
        run([(a, 1), (b, 2)], 409)
        c.post(
            root + "/" + b + "/review",
            json=dict(action="approve", revision=1, expert="u1"),
        ).raise_for_status()
        before = c.get(root + "/history").json()
        run([(a, 1), (b, 2)], 409)
        self.assertEqual(c.get(root + "/history").json(), before)
        self.assertEqual(c.get(root + "/" + b).json()["item"]["status"], "active")
        self.assertEqual(c.get("/api/domains/qc/types/" + foreign).status_code, 200)

    def test_batch_type_review_mixed_outcomes_and_history(self):
        c = self.client
        root, active = self.generation_scope("设备")
        target = active["设备"]["id"]
        names = ["传感器", "仪表", "不相关", "装置", "机器", "探头"]
        keys = [c.post(root, json={"name": n}).json()["id"] for n in names]
        c.post(
            f"{root}/{keys[-1]}/review",
            json={"expert": "u1", "action": "hold", "revision": 1},
        ).raise_for_status()
        items = [
            {
                "id": keys[0],
                "revision": 1,
                "action": "approve",
                "fields": {
                    "name": names[0],
                    "definition": "转换物理信号",
                    "parent": target,
                },
            },
            {"id": keys[1], "revision": 1, "action": "hold"},
            {"id": keys[2], "revision": 1, "action": "reject"},
            {"id": keys[3], "revision": 1, "action": "merge", "target": target},
            {"id": keys[4], "revision": 1, "action": "merge", "target": target},
            {"id": keys[5], "revision": 2, "action": "resume"},
        ]
        body = {"items": items, "expert": "u1", "note": "  设备分类核对  "}
        result = c.post(root + "/batch-review", json=body)
        self.assertEqual(result.status_code, 200, result.text)
        saved = result.json()["items"]
        self.assertEqual([r["id"] for r in saved], keys)
        self.assertEqual(
            [r["status"] for r in saved],
            ["active", "hold", "rejected", "merged", "merged", "pending"],
        )
        self.assertEqual(saved[0]["definition"], "转换物理信号")
        self.assertEqual(saved[0]["parent"], target)
        events = c.get(root + "/history?page_size=6").json()["items"]
        self.assertEqual(len(events), 6)
        for item, record, event in zip(items, saved, reversed(events)):
            self.assertEqual(record["revision"], item["revision"] + 1)
            self.assertEqual(record["reviewer"], "u1")
            self.assertEqual(event["snapshot"], record)
            self.assertEqual(event["action"], item["action"])
            self.assertTrue(event["created"])
            self.assertEqual(event["actor"], "林言")
            self.assertTrue(event["note"].endswith("设备分类核对"))
            if item["action"] == "merge":
                self.assertEqual(record["target"], target)
                self.assertIn("合并至「设备」", event["note"])
        self.assertEqual(c.post(root + "/batch-review", json=body).status_code, 409)
        self.assertEqual(c.get(root + "/history?page_size=6").json()["items"], events)

    def test_batch_type_review_rejects_conflicts_and_rolls_back(self):
        c = self.client
        root, active = self.generation_scope("设备甲", "设备乙")
        target, other = (r["id"] for r in active.values())
        foreign = c.post("/api/domains/vet/types", json={"name": "其他领域"}).json()[
            "id"
        ]
        a = c.post(root, json={"name": "仪器", "definition": "测量工具"}).json()["id"]
        b = c.post(root, json={"name": "探测器"}).json()["id"]
        first = {"id": a, "action": "approve", "revision": 1}
        second = {"id": b, "action": "hold", "revision": 1}
        before = c.get(root + "/history").json()

        def invalid(items, code, expert="u1"):
            response = c.post(
                root + "/batch-review", json={"items": items, "expert": expert}
            )
            self.assertEqual(response.status_code, code, response.text)
            return response.json()["detail"]

        invalid([], 422)
        invalid([first, first], 422)
        invalid([first], 403, "u2")
        invalid([first, dict(second, id=foreign)], 409)
        invalid([first, dict(second, id=target, revision=2)], 409)
        invalid([first, dict(second, revision=2)], 409)
        invalid([first, dict(second, action="resume")], 409)
        invalid([first, dict(second, action="disable")], 422)
        invalid([first, dict(second, action="merge", target=a)], 422)
        invalid([first, dict(second, action="merge", target=foreign)], 422)
        invalid(
            [
                dict(first, action="merge", target=target),
                dict(second, action="merge", target=other),
            ],
            422,
        )
        invalid([first, dict(second, fields={"name": "不能同时修改"})], 422)
        error = invalid([first, dict(second, action="approve")], 422)
        self.assertIn("探测器", error)
        self.assertIn("定义", error)
        invalid(
            [
                first,
                dict(
                    second,
                    action="approve",
                    fields={"name": "仪器", "definition": "同名"},
                ),
            ],
            409,
        )
        self.assertEqual(c.get(root + "/history").json(), before)
        for key in [a, b]:
            row = c.get(f"{root}/{key}").json()["item"]
            self.assertEqual((row["status"], row["revision"]), ("pending", 1))

    def generation_scope(self, *names):
        c = self.client
        domain = c.post("/api/domains", json={"name": "设备工程"}).json()["id"]
        root = f"/api/domains/{domain}/types"
        saved = {}
        for name in names:
            row = c.post(
                root,
                json=dict(
                    name=name,
                    definition="定义" + name,
                    en="EN " + name,
                    positive=["例" + name],
                    negative=["非" + name],
                ),
            ).json()
            saved[name] = c.post(
                root + "/" + row["id"] + "/review",
                json=dict(action="approve", revision=1, expert="u1"),
            ).json()
        return root, saved

    def generate_types(self, root, proposals, pairs, status=200):
        self.server.definition_reply = {
            "types": [
                dict(
                    {"quote": p["name"], "unit": "1", "definition": "生成" + p["name"]},
                    **p,
                )
                for p in proposals
            ]
        }

        def respond(data):
            state = data["state"]
            return {
                "answers": {
                    k: {
                        "choice": pairs.get(
                            (state["proposal"]["name"], target["name"]), "different"
                        )
                    }
                    for k, target in state["types"].items()
                }
            }

        self.server.type_reply = respond
        res = self.client.post(
            root + "/generate", json={"text": "、".join(p["name"] for p in proposals)}
        )
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def test_type_dedup_exact_translations_and_semantic_evidence(self):
        root, items = self.generation_scope("传感器", "控制器")
        key = items["传感器"]["id"]
        proposals = [
            dict(
                name="感测元件",
                en="ＥＮ   传感器",
                aliases=["传感器"],
                definition="定义传感器",
            ),
            dict(name="检测装置", positive=["温度探头"], negative=["执行器"]),
        ]
        pairs = {("检测装置", "传感器"): "same"}
        for _ in range(2):
            generated = self.generate_types(root, proposals, pairs)
            self.assertEqual(generated["ids"], [])
            self.assertEqual(generated["reused"], 1)
            self.assertEqual([r["id"] for r in generated["decisions"]], [key, key])
        data = self.client.get(root + "/" + key).json()
        self.assertEqual(data["item"]["revision"], 2)
        self.assertEqual(data["item"]["aliases"], [])
        self.assertEqual(len(data["item"]["evidence"]), 2)
        self.assertEqual(len(data["checks"]), 2)
        self.assertEqual(data["checks"][1]["exact"][key], ["ＥＮ   传感器", "传感器"])
        state = self.server.calls[-2][1]["state"]
        self.assertEqual(state["proposal"]["positive"], ["温度探头"])
        self.assertEqual(state["proposal"]["evidence"][0]["text"], "检测装置")
        self.assertEqual({x["name"] for x in state["types"].values()}, set(items))
        self.assertTrue(any(row["evidence"] for row in state["types"].values()))
        self.assertEqual(len(self.client.get(root).json()["items"]), 2)

    def test_type_dedup_rechecks_extension_before_reuse(self):
        root, items = self.generation_scope("断路器")
        key = items["断路器"]["id"]
        for name, coverage, outcome, relation in [
            ("真空断路器", ("all", "not_all"), "hierarchy", "narrower"),
            ("开关设备", ("not_all", "all"), "hierarchy", "broader"),
            ("保护元件", ("unknown", "not_all"), "review", "uncertain"),
            ("保护装置", ("not_all", "not_all"), "review", "uncertain"),
        ]:
            self.server.coverage = coverage
            result = self.generate_types(
                root, [dict(name=name)], {(name, "断路器"): "same"}
            )
            r = result["decisions"][0]
            self.assertNotEqual(r["id"], key)
            self.assertEqual(r["outcome"], outcome)
            pair = next(p for p in r["comparisons"] if p["id"] == key)
            self.assertEqual(pair["relation"], relation)
            self.assertEqual(pair["initial_relation"], "same")
            self.assertEqual(pair["coverage"]["reverse"], coverage[1])
        self.assertEqual(
            self.client.get(root + "/" + key).json()["item"], items["断路器"]
        )

    def test_type_dedup_active_evidence_keeps_version_and_expert_record(self):
        root, items = self.generation_scope("测温装置")
        key = items["测温装置"]["id"]
        corpus = root.replace("/types", "/corpus")
        v = self.client.post(
            corpus, files={"files": ("手册.txt", "测温装置的工作原理".encode())}
        ).json()["items"][0]
        self.server.definition_reply = {
            "types": [
                dict(
                    name="传感仪",
                    aliases=["测温装置"],
                    definition="定义测温装置",
                    unit="1",
                    quote="测温装置",
                )
            ]
        }
        before = self.client.get(root + "/history").json()
        for _ in range(2):
            res = self.client.post(root + "/generate", json={"documents": [v["id"]]})
            self.assertEqual(res.json()["reused"], 1)
        self.assertEqual(self.client.get(root + "/history").json(), before)
        details = self.client.get(root + "/" + key).json()
        self.assertEqual(len(details["item"]["evidence"]), 1)
        self.assertEqual(details["checks"][0]["evidence"]["corpus_version"], v["id"])
        usage = self.client.get(
            corpus + "/" + v["asset"] + "/versions/" + v["id"] + "/usage"
        ).json()
        self.assertEqual([r["id"] for r in usage["types"]], [key])

    def test_type_dedup_includes_alias_hits_outside_search_and_respects_rejection(self):
        root, items = self.generation_scope("测量计", "记录仪")
        recorder = items["记录仪"]["id"]
        self.type_search.side_effect = lambda *_: {
            "rrf": [{"id": recorder, "score": 0.2}]
        }
        result = self.generate_types(
            root, [dict(name="仪表", aliases=["测量计"])], {("仪表", "测量计"): "same"}
        )
        self.assertEqual(result["decisions"][0]["id"], items["测量计"]["id"])
        row = self.client.post(root, json={"name": "物理学词汇"}).json()
        self.client.post(
            root + "/" + row["id"] + "/review",
            json=dict(action="reject", expert="u1", revision=1),
        ).raise_for_status()
        skipped = self.generate_types(root, [dict(name="物理学词汇")], {})
        self.assertEqual(skipped["skipped"], 1)
        self.assertEqual(skipped["decisions"], [])

    def test_type_dedup_batch_synonyms_hierarchy_and_different(self):
        root, _ = self.generation_scope()
        generated = self.generate_types(
            root,
            [
                dict(name=n)
                for n in ["传感器", "感测器", "温度传感器", "电子设备", "流量单位"]
            ],
            {
                ("感测器", "传感器"): "same",
                ("温度传感器", "传感器"): "narrower",
                ("电子设备", "传感器"): "broader",
            },
        )
        self.assertEqual(
            [r["outcome"] for r in generated["decisions"]],
            ["new", "reuse", "hierarchy", "hierarchy", "new"],
        )
        self.assertEqual(len(generated["ids"]), 4)
        items = {r["name"]: r for r in self.client.get(root).json()["items"]}
        self.assertTrue(
            all(r["status"] == "pending" and not r["parent"] for r in items.values())
        )
        self.assertEqual(len(items["传感器"]["evidence"]), 2)
        self.assertEqual(items["传感器"]["revision"], 1)
        self.assertEqual(
            generated["decisions"][2]["comparisons"][0]["compared"]["evidence"][0][
                "text"
            ],
            "传感器",
        )

    def test_type_dedup_conflicts_need_expert(self):
        root, items = self.generation_scope("开关", "阀门")
        proposals = [
            dict(name="开关装置", en="en 开关", aliases=["阀门"]),
            dict(name="控制件"),
            dict(name="调节器"),
            dict(name="通断装置", positive=["非开关"]),
            dict(name="开关"),
        ]
        pairs = {
            ("控制件", "开关"): "same",
            ("控制件", "阀门"): "same",
            ("调节器", "阀门"): "uncertain",
            ("通断装置", "开关"): "same",
        }
        result = self.generate_types(root, proposals, pairs)
        self.assertEqual(len(result["ids"]), 5)
        for report in result["decisions"]:
            self.assertEqual(report["outcome"], "review")
            self.assertEqual(report["status"], "hold")
        first = self.client.get(root + "/" + result["ids"][0]).json()
        self.assertEqual(first["checks"][0]["proposal"]["aliases"], ["阀门"])
        self.assertEqual(first["item"]["aliases"], [])
        self.assertEqual(first["item"]["en"], "")
        self.assertEqual(
            self.client.get(root + "/" + items["开关"]["id"]).json()["item"],
            items["开关"],
        )
        path = root + "/" + result["ids"][-1] + "/review"
        approve = dict(action="approve", expert="u1", revision=1)
        self.assertEqual(self.client.post(path, json=approve).status_code, 409)
        self.client.post(path, json=dict(approve, action="resume")).raise_for_status()
        self.assertEqual(
            self.client.post(path, json=dict(approve, revision=2)).status_code, 422
        )
        renamed = self.client.post(
            path,
            json=dict(
                approve, revision=2, fields=dict(name="开关行为", definition="操作行为")
            ),
        ).json()
        self.assertEqual(renamed["status"], "active")
        self.assertEqual(renamed["aliases"], [])

    def test_type_dedup_failure_and_concurrent_catalog_are_atomic(self):
        root, _ = self.generation_scope("传感器")
        proposals = [dict(name="探头")]
        self.type_search.side_effect = RuntimeError("encoder failed")
        self.generate_types(root, proposals, {}, 503)
        self.type_search.side_effect = lambda rows, *_: {
            "rrf": [{"id": rows[0][0], "score": 1}]
        }
        self.generate_types(root, proposals, {("探头", "传感器"): "bad"}, 502)

        def changed(rows, *_):
            self.client.post(root, json={"name": "并发提议"}).raise_for_status()
            return {"rrf": [{"id": rows[0][0], "score": 1}]}

        self.type_search.side_effect = changed
        self.generate_types(root, proposals, {}, 409)
        self.assertEqual(
            {r["name"] for r in self.client.get(root).json()["items"]},
            {"传感器", "并发提议"},
        )

    def test_type_generation_evidence_and_dedup(self):
        root = "/api/domains/vet/types"
        c = self.client
        sample = "车间使用电压表和电流表测量信号。"
        proposed = dict(
            name="测量仪表",
            definition="测量并显示物理量的仪表",
            unit="1",
            quote="电压表和电流表",
            positive=["电压表", "电流表"],
            aliases=["测量仪器"],
        )
        self.server.definition_reply = {
            "types": [proposed, dict(proposed, quote="虚构的引句", name="虚构类型")]
        }
        first = c.post(root + "/generate", json={"text": sample}).json()
        self.assertEqual(first["skipped"], 1)
        key = first["ids"][0]
        self.assertEqual(
            c.post(root + "/generate", json={"text": sample}).json()["ids"], [key]
        )
        item = c.get(root + "/" + key).json()["item"]
        self.assertEqual(len(item["evidence"]), 1)
        self.assertEqual(item["revision"], 1)
        self.assertEqual(item["status"], "pending")
        c.post(
            root + "/" + key + "/review",
            json=dict(action="approve", revision=1, expert="u1"),
        )
        self.assertEqual(
            c.post(root + "/generate", json={"text": sample}).json()["reused"], 1
        )
        doc = c.get("/api/libraries/research/documents").json()[0]
        self.assertEqual(
            c.post(
                "/api/domains/qc/types/generate", json={"documents": [doc["id"]]}
            ).status_code,
            422,
        )
        self.server.fail = True
        self.assertEqual(
            c.post(root + "/generate", json={"text": sample}).status_code, 502
        )

    @patch("backend.ai_review.hybrid_search")
    def test_sequential_review_context_and_conflict(self, search):
        c = self.client
        root = "/api/domains/vet/types"
        lib = "/api/libraries/research/"
        types = {r["name"]: r for r in c.get(root).json()["items"]}
        for name in ("给药途径", "剂型"):
            r = types[name]
            resp = c.post(
                root + "/" + r["id"] + "/review",
                json=dict(
                    expert="u1",
                    revision=r["revision"],
                    action="approve",
                    fields=dict(name=name, definition="已确认的" + name),
                ),
            )
            self.assertEqual(resp.status_code, 200, resp.text)
        items = c.get(lib + "candidates?task=D-021&page_size=10").json()["items"]
        first = lib + "candidates/" + items[0]["id"] + "/ai-review"
        self.assertEqual(c.post(first + "?task=unknown").status_code, 422)
        search.return_value = {"rrf": [{"id": "C-0018"}]}
        self.server.review_reply = lambda data: self.review_answers(data, {})
        created = c.post(first + "?task=D-021").json()
        route = created["concept"]
        self.assertEqual(
            created["ai_review"]["type_context"]["selected"]["id"],
            types["给药途径"]["id"],
        )
        search.return_value = {"rrf": [{"id": route}]}
        for k, candidate in enumerate(items[1:4]):
            self.server.review_reply = lambda data: self.review_answers(
                data, {route: "yes" if k == 0 else "no"}
            )
            result = c.post(lib + "candidates/" + candidate["id"] + "/ai-review").json()
            state = self.server.calls[-1][1]["state"]
            self.assertEqual(state["candidate"]["type"], "剂型")
            self.assertEqual(len(state["candidate"]["type_context"]["sources"]), 2)
            self.assertEqual(state["concepts"][0]["type"], "给药途径")
            self.assertEqual(result["ai_review"]["action"], "hold" if k == 0 else "new")
            if k == 0:
                self.assertTrue(result["ai_review"]["type_conflict"])
        drafts = c.get(lib + "versions").json()["draft"]
        self.assertEqual(
            sorted(d["type"] for d in drafts), ["剂型", "剂型", "给药途径"]
        )
        self.assertTrue(all(not d["forms"] for d in drafts))

    @patch("backend.ai_review.hybrid_search", return_value={"rrf": [{"id": "C-0018"}]})
    def test_candidate_type_override_and_source_disambiguation(self, search):
        c = self.client
        hit = self.ai_candidate("滴剂")
        path = "/api/libraries/research/candidates/" + hit["id"]
        self.assertTrue(hit["type_context"]["ambiguous"])
        chosen = c.post(path + "/type", json=dict(name="处方类别")).json()
        self.assertTrue(chosen["manual"])
        self.assertEqual(chosen["selected"]["name"], "处方类别")
        foreign = c.get("/api/domains/qc/types").json()["items"][0]
        self.assertEqual(
            c.post(path + "/type", json=dict(type_id=foreign["id"])).status_code, 422
        )
        self.assertEqual(
            c.post(path + "/type?task=D-021", json={}).json()["selected"]["name"],
            "剂型",
        )
        tid = next(
            s["id"] for s in hit["type_context"]["sources"] if s["task"] == "D-021"
        )
        self.server.review_reply = lambda data: self.review_answers(
            data, {"type_choice": tid}
        )
        result = c.post(path + "/ai-review").json()
        self.assertEqual(result["ai_review"]["type_context"]["selected"]["id"], tid)
        self.assertEqual(
            c.get("/api/libraries/research/versions").json()["draft"][0]["type_id"], tid
        )

    def test_discovery_type_reuse_and_graph_snapshot(self):
        c = self.client
        root = "/api/domains/vet/types"
        lib = "/api/libraries/research"
        sample = (
            "files",
            ("valve.txt", "智能风阀用于调节气流。".encode(), "text/plain"),
        )
        proposal = dict(
            unit="P0",
            start=0,
            end=4,
            term="智能风阀",
            type="通风设备",
            basis="设备名称",
            decision="accept",
            probabilities={},
        )
        with patch("backend.nlp.supplement", return_value=[proposal]):
            task = self.upload("discovery", [sample], mode="assisted")
            self.assertEqual(self.finish(task)["status"], "complete")
        hit = c.get(lib + "/candidates", params={"task": task, "q": "智能风阀"}).json()[
            "items"
        ][0]
        key = hit["advice"]["type_id"]
        item = c.get(root + "/" + key).json()
        self.assertEqual(item["item"]["status"], "pending")
        self.assertEqual(item["occurrences"][0]["tasks"], [task])
        path = lib + "/candidates/" + hit["id"] + "/review"
        draft = c.post(path, json={"action": "new", "semantic_type": "通风设备"}).json()
        approval = dict(
            action="approve",
            expert="u1",
            revision=1,
            fields={"name": "空气调节设备", "definition": "控制空气流量或状态的装置"},
        )
        self.assertEqual(
            c.post(root + "/" + key + "/review", json=approval).status_code, 200
        )
        renamed = c.get(lib + "/versions").json()["draft"][0]
        self.assertEqual((renamed["type"], renamed["type_id"]), ("空气调节设备", key))
        self.publish(lib)
        graph = self.upload("graph", [sample], entity_types="空气调节设备")
        self.assertEqual(self.finish(graph)["status"], "complete")
        nodes = c.get("/api/tasks/" + graph + "/graph").json()["nodes"]
        node = next(n for n in nodes if n["id"] == draft["concept"])
        self.assertEqual((node["type_id"], node["type"]), (key, "空气调节设备"))
        with patch(
            "backend.nlp.supplement", return_value=[dict(proposal, term="过滤风阀")]
        ) as model:
            sample = (
                "files",
                ("next.txt", "过滤风阀用于过滤。".encode(), "text/plain"),
            )
            again = self.upload("discovery", [sample], mode="assisted")
            self.assertEqual(self.finish(again)["status"], "complete")
            self.assertEqual(
                model.call_args.args[1]["type_catalog"][key]["name"], "空气调节设备"
            )
        row = c.get(
            lib + "/candidates", params={"task": again, "q": "过滤风阀"}
        ).json()["items"][0]
        self.assertEqual(row["type_context"]["selected"]["id"], key)
