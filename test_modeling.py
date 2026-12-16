"""Modeling and fixed-assertion simulations use private, disposable databases."""

import json
import unittest

import test_facts as fixture
from backend import ontology, semantic
from backend.store import database, pack, snapshot

BASE = fixture.BASE


class ModelingTests(unittest.TestCase):
    add_task = fixture.FactTests.add_task
    board = fixture.FactTests.board
    submit = fixture.FactTests.submit
    annotate = fixture.FactTests.annotate

    def setUp(self):
        fixture.FactTests.setUp(self)
        graph = fixture.fixture("D")
        for row in graph["relations"]:
            row.update(raw_predicate=row["predicate"], predicate_source="text")
        graph["evidence"] = {"D/P1": {"text": fixture.TEXT, "unit": "P1"}}
        with database(True) as con:
            con.execute("UPDATE task_docs SET graph=?", (pack(graph),))
            records = [
                {
                    "id": n["id"],
                    "name": n["name"],
                    "type": "产品",
                    "type_id": "product",
                    "forms": [],
                    "en": "",
                    "definition": "定义",
                }
                for n in graph["nodes"]
                if n["id"] != "13"
            ]
            con.execute("UPDATE versions SET snapshot=?", (pack(records),))
            for key, name in (("product", "产品"), ("substance", "物质")):
                item = semantic.blank("vet", name, "测试")
                item.update(id=key, status="active", definition=name + "的定义")
                semantic.save(con, item, "activate", "张三")

    def get(self, path):
        return self.client.get(BASE + path).json()

    def post(self, path, body, status=200):
        res = self.client.post(path if path.startswith("/") else BASE + path, json=body)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def citations(self, **filters):
        return [
            {k: e[k] for k in ("id", "token", "rows")}
            for e in self.board(method="open_ie", **filters)["evidence"]
        ]

    def create(self, kind="predicate", items=None, **fields):
        return self.post(
            "modeling",
            {
                "expert": "expert",
                "base": self.get("modeling")["base"],
                "items": items or self.citations()[:1],
                "fields": {
                    "kind": kind,
                    "reason": "核对原文",
                    "name": "组成",
                    "definition": "产品中包含成分",
                    **fields,
                },
            },
            201,
        )

    def act(self, item, action, status=200, **fields):
        return self.post(
            "modeling/" + item["id"],
            {
                "action": action,
                "expert": "expert",
                "revision": item["revision"],
                **fields,
            },
            status,
        )

    def transfer(self, kind, **fields):
        row = self.act(self.act(self.create(kind, **fields), "submit"), "transfer")
        return self.get("modeling/" + row["id"])

    def pred(self, **fields):
        return self.post(
            "ontology/predicates",
            {"name": "组成", "definition": "包含成分", "zh": ["包含"], **fields},
            201,
        )["id"]

    def link(self, concept="0", **fields):
        return self.post(
            "ontology/bindings",
            {
                "library": "research",
                "library_version": "v1",
                "concept": concept,
                "link": "type_only",
                "class_id": "substance",
                **fields,
            },
            201,
        )["id"]

    def test_data_properties_are_reviewed_separately_from_predicate_matching(self):
        path = "ontology/data-properties"
        body = dict(
            name="含量",
            definition="每毫升所含质量",
            class_id="product",
            unit="mg/mL",
            datatype="decimal",
            minimum="0",
            maximum="50.3",
            min_count=1,
            max_count=2,
        )
        for diff in (
            {"class_id": "unknown"},
            {"name": "  "},
            {"min_count": -1},
            {"min_count": 3},
            {"max_count": 1.5},
            {"minimum": "NaN"},
            {"minimum": "80"},
            {"datatype": "integer"},
            {"datatype": "date"},
            {"allowed_values": ["x"]},
            {"id": "foreign"},
            {"enabled": False},
        ):
            self.post(path, {**body, **diff}, 422)
        key = self.post(path, body, 201)["id"]
        self.post(path, body, 409)
        self.assertFalse(self.get("ontology")["data_properties"])
        self.assertFalse(self.get("change-sets")["items"])
        self.preview(key, status=422)
        self.publish(key)
        p = self.get("ontology")["data_properties"][0]
        self.assertEqual(p["revision"], 1)
        self.assertEqual(p["unit"], "mg/mL")
        self.assertFalse(self.get("modeling")["predicates"])
        self.post(path, body, 409)
        self.post(path, {**body, "id": p["id"], "unit": "g/L"}, 409)
        self.publish(self.pred(name="含量"))
        self.assertEqual(self.get("ontology")["version"], 2)
        edit = {**body, "id": p["id"], "base": 1}
        self.post(path, edit, 409)
        self.publish(self.post(path, {**edit, "enabled": False}, 201)["id"])
        latest = self.get("ontology")
        self.assertFalse(latest["data_properties"][0]["enabled"])
        self.assertEqual(len(latest["predicates"]), 1)
        self.assertEqual(latest["version"], 3)
        self.publish(self.post(path, {**edit, "base": 3}, 201)["id"])
        self.assertTrue(self.get("ontology")["data_properties"][0]["enabled"])

    def test_attribute_evidence_and_enumeration(self):
        row = self.transfer("data_property", class_id="product", datatype="string")
        key = row["destination"]["id"]
        self.assertEqual(self.get("modeling")["existing"][key]["kind"], "data_property")
        self.assertTrue(row["citations"])
        self.publish(key)
        p = self.get("ontology")["data_properties"][0]
        self.assertEqual(p["class_id"], "product")
        data = dict(
            name="状态", definition="制剂状态", class_id="product", datatype="string"
        )
        path = "ontology/data-properties"
        self.post(path, {**data, "allowed_values": ["固态", "固态 "]}, 422)
        self.publish(
            self.post(path, {**data, "allowed_values": ["固态", "液态"]}, 201)["id"]
        )
        self.assertEqual(
            self.get("ontology")["data_properties"][1]["allowed_values"],
            ["固态", "液态"],
        )

    def test_attribute_merges_keep_history_and_recheck_pending_classes(self):
        path = "ontology/data-properties"
        data = dict(
            name="说明", definition="产品说明", class_id="product", datatype="string"
        )
        key = self.post(path, data, 201)["id"]
        self.publish(key)
        pending = self.post(path, {**data, "name": "编号"}, 201)["id"]
        self.post(
            "types/product/review",
            {
                "expert": "expert",
                "action": "merge",
                "revision": 1,
                "target": "substance",
            },
        )
        self.post(
            "ontology/changes/" + pending,
            {"expert": "expert", "action": "approve"},
            422,
        )
        view = self.get("ontology")
        self.assertEqual(view["data_properties"][0]["class_id"], "substance")
        self.assertEqual(view["data_properties"][0]["original_class_id"], "product")
        self.assertEqual(view["changes"][-1]["proposal"]["class_id"], "product")
        self.post(path, {**data, "class_id": "substance"}, 409)

    def test_inverse_reference_uses_one_existing_reverse_predicate(self):
        self.publish(self.pred(subject_type="product", object_type="substance"))
        p = self.get("ontology")["predicates"][0]
        inverse = dict(
            name="组成于",
            definition="反向组成",
            inverse_id=p["id"],
            subject_type="substance",
            object_type="product",
        )
        self.post("ontology/predicates", {**inverse, "object_type": ""}, 422)
        self.publish(self.pred(**inverse))
        records = self.get("ontology")["predicates"]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["inverse_id"], p["id"])
        self.post(
            "ontology/predicates", {**p, "base": p["revision"], "enabled": False}, 409
        )
        self.post("ontology/predicates", {**inverse, "name": "另一反向"}, 409)

    def publish(self, key):
        for action in ("approve", "publish"):
            self.post("ontology/changes/" + key, {"expert": "expert", "action": action})

    def preview(self, *keys, status=200, **options):
        return self.post(
            "change-sets/preview",
            {"task": "T1", "items": list(keys), **options},
            status,
        )

    def save(self, r, status=200, **fields):
        return self.post(
            "change-sets",
            dict(
                {
                    "name": "组合方案",
                    "expert": "expert",
                    "token": r["token"],
                    "plan": r["plan"],
                },
                **fields,
            ),
            status,
        )

    def test_evidence_scope_authority_and_concurrent_writes(self):
        self.add_task("T2")
        e = self.citations()[0]
        self.assertEqual(len(e["rows"]), 2)
        body = {
            "base": self.get("modeling")["base"],
            "expert": "expert",
            "items": [e],
            "fields": {"kind": "fact", "name": "只记事实", "reason": "保留"},
        }
        self.post("modeling", {**body, "expert": "other"}, 403)
        self.post("modeling", {**body, "base": "old"}, 409)
        self.post("modeling", {**body, "items": [{**e, "rows": ["forged"]}]}, 422)
        self.post(
            "modeling", {**body, "items": [{**e, "rows": [r]} for r in e["rows"]]}, 422
        )
        one, two = [{**e, "rows": [r]} for r in e["rows"]]
        m = self.create("fact", items=[two])
        self.act(m, "submit", 422)
        self.act(m, "append", 409, items=[two])
        m2 = self.act(m, "append", items=[one])
        self.act(m, "append", 409, items=[one])
        self.act(m2, "close", 403, expert="other", note="越权")
        closed = self.act(m2, "close", note="仅保留")
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(
            self.client.get("/api/domains/qc/modeling/" + m["id"]).status_code, 404
        )
        self.assertEqual(self.get("modeling")["items"][0]["count"], 1)
        records = self.get("modeling/" + m["id"])
        self.assertEqual(len(records["citations"][0]["rows"]), 2)
        old = self.get("modeling/" + m["id"] + "/revisions/1")
        self.assertEqual(len(old["citations"][0]["rows"]), 1)
        self.assertEqual(
            old["citations"][0]["rows"][0]["quotes"]["P1"]["text"], fixture.TEXT
        )
        self.assertEqual(self.get("change-sets")["items"], [])

    def test_merge_dedup_reject_and_return(self):
        a = self.create(items=self.citations(q="包含"))
        b = self.create(items=self.citations(q="含有"))
        self.act(a, "merge", 409, target=b["id"], target_revision=2, note="相同方向")
        self.assertEqual(
            self.act(a, "merge", target=b["id"], target_revision=1, note="同义")[
                "status"
            ],
            "merged",
        )
        merged = self.get("modeling/" + b["id"])
        self.assertEqual(len(merged["citations"]), 3)
        self.assertEqual(merged["stats"]["positions"], 2)
        self.assertEqual(merged["stats"]["families"], 1)
        approved = self.act(merged, "submit")
        self.act(self.create(), "submit", 409)
        self.act(approved, "reject", 422, note=" ")
        rejected = self.act(approved, "reject", note="不推广")
        draft = self.act(rejected, "reopen", note="再审")
        returned = self.act(self.act(draft, "submit"), "return", note="完善")
        self.assertEqual(returned["status"], "draft")
        self.assertEqual(self.get("change-sets")["items"], [])

    def test_stale_evidence_reconfirmation_never_duplicates_destination(self):
        items = self.citations(q="产品B")
        m = self.create(items=items, zh=["包含"])
        row = self.board(method="open_ie", q="产品B")["items"][0]
        self.submit(row)
        self.act(m, "submit", 409)
        self.act(m, "refresh", 409, base="old")
        m = self.act(m, "refresh", base=self.get("modeling")["base"])
        s = self.act(self.act(m, "submit"), "transfer")
        self.act(s, "transfer", 409)
        r = self.get("modeling/" + m["id"])
        k = r["destination"]["id"]
        before = self.preview(k)
        self.assertEqual(before["sources"][0]["support"], 1)
        self.annotate(self.citations(q="产品B"), role="counter")
        self.assertIsNone(self.preview(k)["impact"])
        changed = self.get("modeling/" + m["id"])
        self.assertTrue(changed["stale"])
        self.assertEqual(changed["latest_citations"][0]["classification"], "counter")
        self.act(s, "reconfirm", 422, evidence_base=changed["evidence_base"])
        self.act(s, "reconfirm", 409, note="核对", evidence_base="old")
        self.act(
            s, "reconfirm", note="现为反例", evidence_base=changed["evidence_base"]
        )
        fresh = self.preview(k)
        self.assertEqual(fresh["sources"][0]["support"], 0)
        self.assertTrue(fresh["warnings"])
        self.assertIsNotNone(fresh["impact"])
        self.assertEqual(len(self.get("change-sets")["items"]), 1)
        self.save(before, 409)
        self.assertEqual(
            self.get("modeling/" + m["id"] + "/revisions/4")["citations"][0][
                "classification"
            ],
            "support",
        )

    def test_lexicon_handoff_only_creates_drafts(self):
        c = self.transfer(
            "concept", library="research", name="产品E", class_id="product"
        )
        a = self.transfer("alias", library="research", concept="0", name="甲产品")
        self.assertEqual(
            a["destination"], {"kind": "draft", "id": "0", "library": "research"}
        )
        with database() as con:
            drafts = dict(con.execute("SELECT concept,payload FROM drafts"))
            self.assertEqual(
                json.loads(drafts[c["destination"]["id"]])["type_id"], "product"
            )
            self.assertEqual(json.loads(drafts["0"])["forms"][0]["language"], "中文")
            self.assertFalse(snapshot(con, "research", "v1")[0]["forms"])
        dup = self.create("alias", library="research", concept="0", name="甲产品")
        self.act(self.act(dup, "submit"), "transfer", 409)
        other = self.create("alias", library="research", concept="0", name="Another")
        self.transfer("alias", library="research", concept="0", name="Product A")
        self.act(other, "submit", 409)

    def test_class_changes_never_mutate_active_hierarchy(self):
        proposal = self.transfer("class", name="复方产品", parent="product")
        k = proposal["destination"]["id"]
        self.assertEqual(self.get("modeling")["existing"][k]["status"], "pending")
        self.assertEqual(
            self.transfer("existing", target=k)["destination"]["kind"], "type"
        )
        s = self.transfer("parent", target="product", parent="substance")
        self.assertEqual(s["destination"]["kind"], "type_edit")
        with database() as con:
            self.assertEqual(semantic.all_types(con, "vet")["product"]["parent"], "")
        bad = self.create("parent", target="product", parent="product")
        self.act(bad, "submit", 422)
        self.assertEqual(self.get("ontology")["version"], 0)

    def test_existing_feedback_model_and_binding_routes(self):
        pf = self.post(
            "/api/tasks/T1/predicate-feedback",
            {"relation": "D/R0", "name": "组成", "definition": "含有"},
            201,
        )["id"]
        self.post("ontology/predicates", {"name": "组成", "definition": "同名"}, 409)
        self.assertEqual(self.transfer("existing", target=pf)["destination"]["id"], pf)
        oc = self.link()
        self.assertEqual(self.transfer("existing", target=oc)["destination"]["id"], oc)
        self.assertEqual(self.preview(pf, oc)["impact"]["after"]["mapped"], 2)
        self.assertEqual(len(self.get("change-sets")["items"]), 2)
        self.assertEqual(self.get("ontology")["version"], 0)
        for key, link in (("5", "subclass"), ("9", "type_only")):
            s = self.transfer(
                "binding",
                library="research",
                concept=key,
                link=link,
                class_id="product",
            )
            self.assertEqual(
                self.get("modeling")["existing"][s["destination"]["id"]]["proposal"][
                    "link"
                ],
                link,
            )

    def test_expression_and_scope_route_to_single_existing_predicate(self):
        self.publish(self.pred())
        p = self.get("ontology")["predicates"][0]
        expr = self.transfer("expression", target=p["id"], zh=["含有"], en=["contains"])
        key = expr["destination"]["id"]
        report = self.preview(key)
        self.assertEqual(report["impact"]["delta"]["added"], 1)
        self.publish(key)
        scope = self.transfer("scope", target=p["id"], subject_type="substance")
        impact = self.preview(scope["destination"]["id"])["impact"]
        self.assertEqual(impact["delta"]["lost"], 3)
        self.assertEqual(impact["after"]["needs_review"], 3)
        self.assertEqual(len(self.get("ontology")["predicates"]), 1)

    def test_dependency_order_and_replay_do_not_write_to_graph_or_configuration(self):
        original = self.client.get("/api/tasks/T1/graph").json()
        p = self.pred(subject_type="substance")
        b = self.link()
        without = self.preview(p)["impact"]
        self.assertEqual(without["after"]["needs_review"], 2)
        self.assertIn("主语类型不符", without["rows"][0]["after"]["details"][0])
        self.preview(p, p, status=422)
        self.preview(p, status=404, task="bad")
        missing = self.preview(p, dependencies=[[p, b]])
        self.assertIn("缺少前置", missing["errors"][0])
        self.assertIsNone(missing["impact"])
        self.save(missing, 409)
        self.assertIn(
            "循环", self.preview(p, b, dependencies=[[p, b], [b, p]])["errors"][0]
        )
        report = self.preview(p, b, dependencies=[[p, b]])
        self.assertEqual([r["id"] for r in report["changes"]], [b, p])
        a = report["impact"]
        self.assertEqual(
            a["after"], {"mapped": 2, "unmapped": 1, "mapped_positions": 1}
        )
        self.assertEqual(a["effects"][p], a["effects"][b])
        self.assertEqual(a["effects"][b]["mapped"], 2)
        self.assertEqual(self.client.get("/api/tasks/T1/graph").json(), original)
        with database() as con:
            self.assertEqual(ontology.published(con, "vet"), (0, {}, {}))
            self.assertEqual(
                con.execute("SELECT count(*) FROM modeling_events").fetchone()[0], 0
            )

    def test_structure_and_legacy_labels_cannot_become_raw_expressions(self):
        graph = fixture.fixture("D")
        graph["relations"][0].update(predicate_source="structure", raw_predicate="包含")
        self.add_task("legacy", graph=graph)
        impact = self.preview(self.pred(), task="legacy", method="all")["impact"]
        self.assertEqual(
            (impact["total"], impact["skipped"], impact["rows"]), (3, 3, [])
        )

    def test_class_version_changes_invalidate_transfer_and_saved_plan(self):
        key = self.pred(subject_type="product")
        report = self.preview(key)
        draft = self.create("existing", target=key)
        with database(True) as con:
            active = semantic.all_types(con, "vet")["product"]
            active["definition"] = "更新定义"
            semantic.save(con, active, "edit", "张三")
        self.save(report, 409)
        self.act(draft, "submit", 409)
        new = self.act(draft, "refresh", base=self.get("modeling")["base"])
        self.assertEqual(self.act(new, "submit")["status"], "submitted")
        with database(True) as con:
            active["status"] = "disabled"
            semantic.save(con, active, "disable", "张三")
        self.assertIsNone(self.preview(key)["impact"])

    def test_version_conflict_and_saved_report_history(self):
        k = self.link()
        r = self.preview(k)
        self.save(r, 403, expert="other")
        saved = self.save(r)
        uri = "change-sets/" + saved["id"]
        self.assertFalse(self.get(uri)["stale"])
        self.post("ontology/changes/" + k, {"expert": "expert", "action": "approve"})
        self.assertTrue(self.get(uri)["stale"])
        self.save(r, 409)
        newer = self.preview(k)
        self.save(newer, id=saved["id"], revision=1)
        self.save(newer, 409, id=saved["id"], revision=1)
        self.assertEqual(self.get(uri + "?revision=1")["report"], r)
        with database(True) as con:
            con.execute(
                "INSERT INTO versions SELECT library,'v2',created,snapshot,changes FROM versions"
            )
            con.execute("UPDATE libraries SET version='v2'")
        errors = self.preview(k)["errors"]
        self.assertIn("词库版本", errors[0])
        self.assertTrue(self.get(uri)["stale"])
        self.post(uri + "/archive", {"expert": "expert", "note": "换版", "revision": 2})
        self.assertEqual(self.get(uri)["status"], "archived")
        self.save(newer, 409, id=saved["id"], revision=3)

    def test_switched_ambiguous_and_duplicate_resource_changes(self):
        self.publish(self.pred())
        old = self.get("ontology")["predicates"][0]
        new = self.pred(name="成分包含")
        self.assertEqual(self.preview(new)["impact"]["after"]["needs_review"], 2)
        off = self.pred(id=old["id"], base=old["revision"], enabled=False)
        self.assertEqual(self.preview(new, off)["impact"]["delta"]["switched"], 2)
        pf = self.post(
            "/api/tasks/T1/predicate-feedback",
            {"relation": "D/R2", "target": old["id"]},
            201,
        )["id"]
        self.assertIn("同一资源", self.preview(pf, off)["errors"][0])
        self.publish(off)
        self.assertIn("目标谓词已变更", self.preview(pf)["errors"][0])
