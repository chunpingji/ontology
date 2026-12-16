"""Offline regression checks for the captured DOCX and the experiment outputs."""

import csv
import unittest
from itertools import product

from backend.documents import ROOT, SAMPLE, read_units
from experiments.micrograph import build, extract
from experiments.p1.structured import validate

FOLDER = ROOT / "outputs/micrograph"


class MicrographTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.stats = build.assemble(FOLDER / "xhigh")
        cls.edges = {e["id"]: e for e in cls.graph["edges"]}
        cls.units = {
            u.code: u.text for u in read_units(SAMPLE.name, SAMPLE.read_bytes())
        }

    def test_all_requests_used_thinking_xhigh(self):
        rows = build.lines(FOLDER / "xhigh/requests.jsonl")
        self.assertEqual(self.graph["generation"], extract.generation("xhigh"))
        self.assertEqual(len(rows), 17)
        for r in rows:
            self.assertTrue(r["thinking"])
            self.assertEqual(
                (r["reasoning_effort"], r["template_effort"]), ("xhigh", "xhigh")
            )
            self.assertGreater(
                r["usage"]["completion_tokens_details"]["reasoning_tokens"], 0
            )
        self.assertEqual(self.stats["rejected"], [])

    def test_schema_is_closed(self):
        schema = build.load(FOLDER / "response_format.json")["json_schema"]["schema"]
        row = build.lines(FOLDER / "xhigh/answers.jsonl")[0]["answer"]["relations"][0]
        for change in (
            {"predicate": "传播"},
            {"subject_type": "药品"},
            {"unverified": "yes"},
        ):
            self.assertFalse(validate({"relations": [dict(row, **change)]}, schema))
        self.assertFalse(
            validate(
                {"relations": [{k: v for k, v in row.items() if k != "objects"}]},
                schema,
            )
        )

    def test_evidence_is_verbatim(self):
        for e in self.edges.values():
            ev = self.graph["evidence"][e["evidence"]]
            text = self.units[ev["unit"]]
            parts = [
                ev["clause"],
                ev["trigger"],
                e["subject_span"],
                e["object_span"],
                *ev["qualifiers"],
            ]
            if ev["previous"]:
                parts.append(ev["previous"])
            for a in parts:
                self.assertEqual(text[a["start"] : a["end"]], a["text"])
            self.assertLessEqual(e["subject_span"]["end"], ev["trigger"]["start"])
            self.assertLessEqual(ev["trigger"]["end"], e["object_span"]["start"])
            self.assertLessEqual(e["object_span"]["end"], ev["clause"]["end"])

    def test_only_the_group_statement_expands(self):
        pairs = {(e["subject"], e["object"]): e for e in self.edges.values()}
        self.assertEqual(len(pairs), 45)
        expected = set(
            product(
                ["蛔虫", "绦虫", "钩虫", "球虫", "吸虫"],
                ["食欲下降", "精神差", "营养不良", "腹泻", "便血"],
            )
        )
        self.assertEqual(
            {k for k, v in pairs.items() if v["basis"] == "expanded"}, expected
        )
        for k in expected:
            e = pairs[k]
            parent = self.edges[e["derived_from"]]
            self.assertEqual(
                (parent["subject"], parent["object"], parent["basis"]),
                ("肠道寄生虫", k[1], "direct"),
            )
            self.assertEqual(e["evidence"], parent["evidence"])
            self.assertIn(
                e["subject_span"], self.graph["evidence"][e["evidence"]]["members"]
            )
        for k in build.EXAMPLES:
            self.assertEqual(pairs[k]["basis"], "expanded")
        for outcome in ("贫血", "死亡"):
            self.assertEqual(
                {s for s, o in pairs if o == outcome}, {"体外寄生虫", "钩虫", "吸虫"}
            )
        self.assertIn(("幼虫", "肺部感染"), pairs)
        self.assertNotIn(("心丝虫", "肺部感染"), pairs)

    def test_corrupt_listing_and_negation_are_rejected(self):
        item = next(
            r for r in build.lines(FOLDER / "xhigh/answers.jsonl") if r["listing"]
        )
        row = item["answer"]["relations"][0]
        bad = dict(item, listing={"members": item["listing"]["members"][:-1]})
        with self.assertRaises(ValueError):
            list(build.ground(bad, row, []))
        negative = dict(item, input=dict(item["input"], left="肠道寄生虫不会"))
        with self.assertRaises(ValueError):
            list(build.ground(negative, row, []))

    def test_mapping_is_independent(self):
        self.assertEqual(len(self.graph["nodes"]), 26)
        nodes = {n["id"]: n for n in self.graph["nodes"]}
        self.assertEqual(
            [n["name"] for n in nodes.values() if n["active_type_id"]], ["吸虫"]
        )
        p = self.graph["ontology"]["predicate"]
        for e in self.edges.values():
            self.assertEqual(nodes[e["source"]]["class_id"], p["subject_type"])
            self.assertEqual(nodes[e["target"]]["class_id"], p["object_type"])
            self.assertEqual(e["predicate_id"], p["id"])
            self.assertEqual(e["mapping_status"], "needs_review")
            self.assertEqual(e["review_status"], "unreviewed")

    def test_controls_exclude_wrong_predicate_scopes(self):
        for control, count in [("run-a", 20), ("run-b", 19)]:
            g, a = build.assemble(FOLDER / control)
            self.assertEqual(a["basis"], {"direct": count, "expanded": 25})
            self.assertEqual([r["object"] for r in a["rejected"]], ["贫血"] * 3)
            build.evaluate(g, a)
            self.assertEqual(a["example_hits"], 8)

    def test_files_match_replay(self):
        self.assertEqual(build.load(FOLDER / "graph.json"), self.graph)
        with (FOLDER / "triples.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), len(self.edges))
        for r in rows:
            e = self.edges[r["关系编号"]]
            self.assertEqual(
                [r["主语"], r["规范谓词"], r["宾语"]],
                [e["subject"], e["predicate"], e["object"]],
            )
            self.assertEqual(bool(r["列举依据"]), e["basis"] == "expanded")


if __name__ == "__main__":
    unittest.main()
