"""Document facts and evidence groups. Every test uses a private SQLite database."""

import hashlib
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import fact_imports
from backend.api import app
from backend.fact_sources import fingerprint
from backend.store import SCHEMA, database, pack
from experiments.p1.review_package import prepare

BASE = "/api/domains/vet/"
TEXT = "产品A包含产品B、产品C。产品A含有产品D。"


def part(a, b):
    return {"start": a, "end": b, "text": TEXT[a:b]}


def fixture(doc):
    graph = {"nodes": [], "mentions": [], "relations": [], "evidence": {}}
    for start, end in [(0, 3), (5, 8), (9, 12), (13, 16), (18, 21)]:
        name = TEXT[start:end]
        graph["nodes"].append(
            {"id": str(start), "name": name, "type_id": "product", "type": "产品"}
        )
        graph["mentions"].append(
            {
                "id": "m" + str(start),
                "node": str(start),
                "document": doc,
                "unit": "P1",
                **part(start, end),
            }
        )
    for i, (s, p, o) in enumerate([(0, 3, 5), (0, 3, 9), (13, 16, 18)]):
        graph["relations"].append(
            {
                "id": doc + "/R" + str(i),
                "evidence": doc + "/P1",
                "subject": str(s),
                "subject_mention": "m" + str(s),
                "object": str(o),
                "object_mention": "m" + str(o),
                "predicate": TEXT[p : p + 2],
                "predicate_start": p,
                "predicate_end": p + 2,
                "polarity": "肯定",
                "modality": "陈述",
                "extraction_method": "open_ie",
            }
        )
    graph["relation_candidates"] = [
        {
            "id": doc + "/RC" + status,
            "status": status,
            "evidence": doc + "/P1",
            "subject": None,
            "object": part(5, 8),
            "predicate": "包含",
            "predicate_start": 3,
            "predicate_end": 5,
            "reason": "缺主语",
            "polarity": "肯定",
            "modality": "陈述",
        }
        for status in ("pending", "accepted", "excluded")
    ]
    return graph


class FactTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for change in (
            patch.dict(os.environ, WORKBENCH_DB=str(self.root / "test.db")),
            patch.object(fact_imports, "OUTPUTS", self.root),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        with database(True) as c:
            c.executescript(SCHEMA)
            c.executescript("""
             INSERT INTO domains VALUES ('vet','兽药'),('qc','质控');
             INSERT INTO members VALUES ('expert',NULL,'张三','领域专家'),('other',NULL,'李四','知识工程师');
             INSERT INTO libraries VALUES ('research','vet','研发','v1');
             INSERT INTO versions VALUES ('research','v1','now','{}','[]');
             INSERT INTO corpus_files(id,domain,title,category,source,updated) VALUES ('file','vet','产品','测试','本地','now');
            """)
        self.add_task("T1")

    def add_task(self, task, doc="D", number=1, graph=None):
        with database(True) as c:
            if not c.execute("SELECT 1 FROM documents WHERE id=?", (doc,)).fetchone():
                c.execute(
                    "INSERT INTO documents VALUES(?,'research','test.txt',?,?)",
                    (doc, "hash" + doc, TEXT.encode()),
                )
                c.execute(
                    "INSERT INTO corpus_versions VALUES(?,'vet','file',?,?,?,'now','',NULL)",
                    ("CV" + doc, number, doc, "hash" + doc),
                )
                c.execute("INSERT INTO units VALUES(?,'P1','第一段',?)", (doc, TEXT))
                c.execute("INSERT INTO units VALUES(?,'P2','第二段','含量')", (doc,))
            config = pack(
                {"type_catalog": {"product": {"name": "产品", "status": "active"}}}
            )
            c.execute(
                "INSERT INTO tasks(id,kind,library,version,config,status) VALUES(?,'graph','research','v1',?,'complete')",
                (task, config),
            )
            c.execute(
                "INSERT INTO task_docs VALUES(?,?,'test.txt','complete',NULL,?)",
                (task, doc, pack(graph or fixture(doc))),
            )

    def board(self, **filters):
        return self.client.get(BASE + "facts", params=filters).json()

    def submit(self, item, action="confirmed", status=200, **args):
        body = {
            "task": item["task"],
            "revision": item["revision"],
            "expert": "expert",
            "action": action,
            "note": "专家核对",
            **args,
        }
        result = self.client.post(BASE + "facts/" + item["id"] + "/review", json=body)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def detail(self, item):
        return self.client.get(
            BASE + "facts/" + item["id"], params={"task": item["task"]}
        ).json()

    def annotate(self, items, action="role", status=200, **args):
        body = {
            "expert": "expert",
            "note": "核对义项",
            "items": [{"id": e["id"], "token": e["token"]} for e in items],
            "action": action,
            **args,
        }
        result = self.client.post(BASE + "fact-groups", json=body)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def test_review_lifecycle_and_immutable_sources(self):
        original = self.client.get("/api/tasks/T1/graph").json()
        self.assertEqual(len(self.board()["items"]), 4)
        row = self.board(source="pending")["items"][0]
        self.submit(row, status=403, expert="other")
        self.submit(row, status=404, task="wrong")
        self.submit(row, status=422)
        self.submit(row, "rejected", status=422, note=" ")
        value = deepcopy(row["statement"])
        for bad in (
            dict(unit="P2", **part(0, 3)),
            dict(unit="P1", **part(5, 8)),
            {"unit": "P1", "text": "其他", "start": 0, "end": 3},
        ):
            value["subject"] = bad
            self.submit(row, "corrected", status=422, statement=value)
        value["subject"] = dict(unit="P1", **part(0, 3))
        value["qualifiers"] = [dict(unit="P1", **part(0, 2))]
        self.submit(row, "corrected", statement=value)
        self.submit(row, status=409)
        edited = self.detail(row)
        self.assertEqual(edited["statement"], value)
        self.assertEqual(edited["original"], row["statement"])
        self.submit(edited, status=409)
        self.submit(edited, "reopen")
        self.submit(self.detail(row), "rejected")
        reviewed = self.detail(row)
        self.assertEqual(
            [h["action"] for h in reviewed["history"]],
            ["rejected", "unreviewed", "corrected"],
        )
        self.assertNotIn("counter", self.board()["stats"]["classifications"])
        self.assertEqual(self.client.get("/api/tasks/T1/graph").json(), original)
        self.assertEqual(
            self.client.get(
                "/api/domains/qc/facts/" + row["id"] + "?task=T1"
            ).status_code,
            404,
        )
        with database() as c:
            for table in (
                "ontology_changes",
                "predicate_feedback",
                "drafts",
                "semantic_types",
            ):
                self.assertEqual(
                    c.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0
                )

    def test_dedup_positions_families_and_disagreements(self):
        self.add_task("T2")
        self.add_task("T3", "E", 2)
        s = self.board(method="open_ie")["stats"]
        self.assertEqual(
            [s[k] for k in ("rows", "distinct", "documents", "families", "positions")],
            [9, 6, 2, 1, 4],
        )
        data = self.board(corpus_version="CVD", method="open_ie", q="包含")
        s = data["stats"]
        self.assertEqual((s["rows"], s["distinct"], s["positions"]), (4, 2, 1))
        self.assertEqual(s["types"], {"产品 → 产品": 4})
        self.assertEqual(s["classifications"], {"unreviewed": 2})
        one, two, three, _ = data["items"]
        self.assertNotEqual(one["id"], two["id"])
        self.submit(one)
        self.submit(two)
        self.submit(three)
        stats = self.board()["stats"]
        self.assertEqual(stats["classifications"]["support"], 2)
        self.assertEqual(stats["support_positions"], 1)
        self.submit(self.detail(two), "reopen")
        self.submit(self.detail(two), "rejected")
        self.assertEqual(
            self.board(task=one["task"])["stats"]["classifications"]["dispute"], 1
        )

    def test_correction_swaps_roles_and_keeps_conflicts_visible(self):
        self.add_task("T2")
        data = self.board(method="open_ie", q="产品B")
        first, second = data["items"]
        self.submit(first)
        value = deepcopy(second["statement"])
        value["subject"], value["object"] = value["object"], value["subject"]
        self.submit(second, "corrected", statement=value)
        data = self.board(method="open_ie", q="产品B")
        self.assertEqual(data["stats"]["classifications"], {"dispute": 2})
        self.assertEqual(self.detail(second)["entities"]["subject"]["node"], "5")

    def test_group_split_merge_rollback_and_counterexamples(self):
        items = self.board(method="open_ie")["evidence"]
        self.annotate([items[0]], role="counter", status=422)
        self.annotate([items[0]], role="neutral", expert="other", status=403)
        self.submit(self.board()["items"][0])
        self.annotate([items[1], items[0]], role="dispute", status=409)
        self.assertNotIn("dispute", self.board()["stats"]["classifications"])
        data = self.board(method="open_ie")
        e = data["evidence"][0]
        self.annotate([e], role="counter")
        self.assertEqual(self.board()["stats"]["classifications"]["counter"], 1)
        stats = self.board(conclusion="counter")["stats"]
        self.assertEqual(stats["counter_documents"], 1)
        self.assertEqual(stats["counter_positions"], 1)
        self.assertEqual(stats["rows"], 1)
        self.annotate([e], role="auto", status=409)
        other = data["evidence"][2]["group"]
        e = self.board()["evidence"][0]
        new = self.annotate([e], "move", name="含有成分")["target"]
        self.assertEqual(len(self.board(method="open_ie")["groups"]), 3)
        self.assertEqual(self.board(q="含有成分")["groups"][0]["id"], new)
        self.annotate([self.board()["evidence"][0]], "move", target=other)
        grouped = self.board(method="open_ie")
        group = next(g for g in grouped["groups"] if g["id"] == other)
        self.assertEqual(group["stats"]["expressions"], {"包含": 1, "含有": 1})
        self.annotate([grouped["evidence"][0]], "reset")
        self.assertEqual(self.board()["evidence"][0]["group"], e["group"])
        self.assertEqual(len(self.detail(data["items"][0])["annotations"]), 4)

    def test_negative_plans_conditions_legacy_and_structural_labels(self):
        for index, updates in enumerate(
            [
                {"polarity": "否定"},
                {"modality": "计划"},
                {"conditions": [dict(unit="P1", **part(13, 16))]},
            ]
        ):
            r = self.board(method="open_ie")["items"][index]
            self.submit(r, "corrected", statement={**r["statement"], **updates})
        self.assertEqual(self.board()["stats"]["classifications"]["context"], 3)
        graph = fixture("D")
        _old, structure, header = graph["relations"]
        for r in graph["relations"]:
            del r["predicate_start"], r["predicate_end"]
        structure.update(
            predicate_source="structure",
            predicate="结构标签",
            extraction_method="table",
        )
        header.update(
            predicate_source="header",
            raw_predicate="含量",
            predicate_evidence=["D/P2"],
            extraction_method="table",
            modality="表格陈述",
        )
        self.add_task("T2", graph=graph)
        r0, r1, r2 = self.board(task="T2", source="graph")["items"]
        self.submit(r0, status=422)
        self.submit(r1)
        self.submit(r2)
        s = self.board(task="T2", source="graph")["stats"]
        self.assertEqual(s["positions"], 1)
        self.assertEqual(s["expressions"], {"含量": 1})
        self.assertEqual(
            s["classifications"], {"unreviewed": 1, "context": 1, "support": 1}
        )
        self.assertIn("P2", self.detail(r2)["quotes"])

    def test_task_mapping_and_manual_senses_remain_separate(self):
        graph = fixture("D")
        for row in graph["relations"]:
            row.update(
                mapping_status="mapped",
                ontology_predicate="predicate1",
                ontology_predicate_name="含有成分",
                extraction_method="ontology",
            )
        self.add_task("T2", graph=graph)
        guided = self.board(method="ontology")
        self.assertEqual(len(guided["groups"]), 1)
        self.assertEqual(guided["groups"][0]["name"], "含有成分")
        self.assertEqual(guided["stats"]["expressions"], {"包含": 2, "含有": 1})
        self.assertEqual(guided["stats"]["classifications"], {"unreviewed": 3})
        self.assertEqual(self.board(source="graph")["stats"]["distinct"], 3)
        self.annotate([guided["evidence"][0]], "move", name="另一个义项")
        self.assertEqual(self.board(mapping="mapped")["stats"]["rows"], 3)
        self.assertEqual(len(self.board(method="open_ie")["groups"]), 2)
        self.assertEqual(
            self.board(method="open_ie")["stats"]["mappings"], {"unmapped": 3}
        )

    def test_historical_quotes_are_pinned_and_empty_tasks_remain_selectable(self):
        graph = fixture("D")
        graph["evidence"]["D/P1"] = {"text": TEXT, "unit": "P1", "location": "历史段落"}
        self.add_task("T2", graph=graph)
        with database(True) as c:
            c.execute(
                "INSERT INTO corpus_units VALUES('CVD','P1','新坐标','不同的段落')"
            )
        item = self.board(task="T2")["items"][0]
        quote = self.detail(item)["quotes"]["P1"]
        self.assertTrue(quote["historical"])
        self.assertEqual(quote["text"], TEXT)
        graph.update(relations=[], relation_candidates=[])
        self.add_task("empty", graph=graph)
        empty = self.board(task="empty")
        self.assertIn("empty", empty["options"]["task"])
        self.assertEqual(empty["stats"]["rows"], 0)

    def test_authorized_import_preview_integrity_and_idempotency(self):
        path = self.root / "run"
        path.mkdir()
        graph = self.client.get("/api/tasks/T1/graph").json()
        metadata = {
            "source": "D",
            "digest": "hashD",
            "corpus_version": "CVD",
            "graph": fingerprint(graph),
            "task": None,
            "version": "p1",
            "identity": "r",
            "qwen_model": "m",
            "decider_model": "d",
        }
        row = {
            "id": "D/P1_0/ids/1",
            "segment": "P1_0",
            "kind": "novel",
            "decision": "accept",
            "method": "ids",
            "evidence": "D/P1",
            "unit": "P1",
            "document": "D",
            "corpus_version": "CVD",
            "subject": part(0, 3),
            "object": part(5, 8),
            "predicate": "包含",
            "predicate_start": 3,
            "predicate_end": 5,
            "polarity": "肯定",
            "modality": "陈述",
            "conditions": [],
            "qualifiers": [],
        }
        (path / "run.json").write_text(pack(metadata), "utf8")
        result = pack({"rows": [row, dict(row, decision="reject")]}).encode()
        (path / "results.jsonl").write_bytes(result)
        (path / "summary.json").write_text(
            pack(
                {
                    "results_sha256": hashlib.sha256(result).hexdigest(),
                    "decisions": {"accept": 1},
                }
            ),
            "utf8",
        )
        package = prepare(path)
        (path / "results.jsonl").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            prepare(path)
        file = path / "p1-review.json"
        file.write_text(pack(package), "utf8")

        def preview():
            return self.client.get(BASE + "fact-imports?task=T1").json()

        batch = preview()[0]
        self.assertFalse(self.board(source="p1")["items"])
        body = {"expert": "expert", "task": "T1", "batch": batch["batch"]}

        def send(expert="expert"):
            return self.client.post(
                BASE + "fact-imports", json={**body, "expert": expert}
            )

        self.assertEqual(send("other").status_code, 403)
        for k in ("graph", "digest", "corpus_version"):
            bad = deepcopy(package)
            bad["metadata"][k] = "mismatch"
            file.write_text(pack(bad), "utf8")
            self.assertFalse(preview())
        bad = deepcopy(package)
        bad["rows"][0]["subject"]["text"] = "冒充原文"
        file.write_text(pack(bad), "utf8")
        self.assertEqual(send().status_code, 409)
        self.assertFalse(preview())
        file.write_text(pack(package), "utf8")
        self.assertTrue(send().json()["created"])
        self.assertFalse(send().json()["created"])
        imported = self.board(source="p1")["items"]
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0]["status"], "unreviewed")
        self.assertEqual(self.detail(imported[0])["imported"]["actor"], "expert")
        self.assertEqual(self.board()["stats"]["distinct"], 4)
        self.assertEqual(self.client.get("/api/tasks/T1/graph").json(), graph)
