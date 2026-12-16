"""Offline replay tests; no model endpoint or live workbench is needed."""

import csv
import json
import unittest
from copy import deepcopy
from pathlib import Path

from backend import store
from backend.documents import ROOT, SAMPLE, Unit, digest, read_units
from experiments.p1 import structured
from experiments.p1.propose import load

from . import compile as compiler
from . import graph, probes, report, run

OUT = ROOT / "outputs/ontology-driven"
CHECK = Path(__file__).with_name("checks") / "docx.json"


class DerivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings, cls.plans = run.plans_from(OUT)
        cls.batch = load(OUT / "inputs.json")

    def test_no_doc_in_compiler_and_no_trial_in_main_input(self):
        logs = [
            json.loads(x)
            for x in (OUT / "requests.jsonl").read_text(encoding="utf8").splitlines()
        ]
        requests = {r["batch"]: r for r in logs if "error" not in r}
        for p in self.plans:
            body = compiler.payload(
                self.settings["model"],
                compiler.AUTHOR,
                p["card"],
                compiler.AUTHOR_FORMAT,
            )
            self.assertEqual(
                set(json.loads(body["messages"][1]["content"])),
                {"subject", "predicate", "object"},
            )
            self.assertEqual(
                requests[p["key"]]["request_sha256"], digest(store.pack(body).encode())
            )
        self.assertEqual(sum(p["status"] == "published" for p in self.plans), 1)
        active = [p for p in self.plans if p["status"] == "published"]
        parsed = run.focus_frames(read_units(SAMPLE.name, SAMPLE.read_bytes()), active)
        self.assertEqual(
            parsed["frames"],
            [f for f in self.batch["frames"] if f["plan"] == active[0]["key"]],
        )

    def test_swap_roles_and_change_domain_without_changing_engine(self):
        cat = self.settings["catalog"]
        resource = deepcopy(cat["properties"][0]["property"])
        classes = deepcopy(cat["classes"])
        left, right = resource["subject_type"], resource["object_type"]
        for key, label in [(left, "出版社"), (right, "图书")]:
            classes[key].update(
                name=label,
                definition=label,
                en="",
                positive=[],
                negative=[],
                aliases=[],
                ancestors=[],
            )
        resource.update(
            name="出版作品", definition="出版社指向出版的图书", expressions=["出版"]
        )
        one = compiler.definition(resource, classes)
        resource.update(
            name="出版单位",
            definition="图书指向出版社",
            subject_type=right,
            object_type=left,
            expressions=["由"],
        )
        two = compiler.definition(resource, classes)

        def fields(card):
            return compiler.contract(card)["json_schema"]["schema"]["properties"][
                "relations"
            ]["items"]["properties"]

        self.assertEqual(fields(one)["subject_type"]["enum"], ["出版社"])
        self.assertEqual(fields(two)["object_type"]["enum"], ["出版社"])
        self.assertEqual(fields(two)["predicate"]["enum"], ["出版单位"])
        doc = Unit("U", "test", "甲社出版《晨光》。《晚风》由乙社发行。")
        frames = run.focus_frames(
            [doc], [{"key": "A", "card": one}, {"key": "B", "card": two}]
        )["frames"]
        self.assertEqual(
            [(f["plan"], f["data"]["focus"]["expression"]) for f in frames],
            [("A", "出版"), ("B", "由")],
        )
        s, o, _ = graph.ground(
            frames[0], {"subject": "甲社", "object": "晨光", "qualifiers": []}
        )
        self.assertLess(s["end"], o["start"])
        resource.update(object_type="")
        self.assertEqual(
            fields(compiler.definition(resource, classes))["object_type"]["enum"], [""]
        )
        resource.update(enabled=False)
        with self.assertRaises(ValueError):
            compiler.definition(resource, classes)

    def test_schema_does_not_accept_reversed_roles(self):
        for p in self.plans:
            c = p["card"]
            row = {
                "subject_type": (c["subject"] or {}).get("name", ""),
                "object_type": (c["object"] or {}).get("name", ""),
                "predicate": c["predicate"]["name"],
                "subject": "甲",
                "object": "乙",
                "stance": "陈述",
                "qualifiers": [],
            }
            spec = p["response_format"]["json_schema"]["schema"]
            self.assertTrue(structured.validate({"relations": [row]}, spec))
            self.assertFalse(
                structured.validate({"relations": [dict(row, unexpected=True)]}, spec)
            )
            self.assertFalse(
                structured.validate({"relations": [dict(row, predicate="other")]}, spec)
            )
            if row["subject_type"] != row["object_type"]:
                row["subject_type"], row["object_type"] = (
                    row["object_type"],
                    row["subject_type"],
                )
                self.assertFalse(structured.validate({"relations": [row]}, spec))

    def test_spacy_repeat_disambiguation_and_unmatched_text(self):
        f = next(
            f
            for f in self.batch["frames"]
            if f["unit"] == "P33" and f["trigger_start"] == 180
        )
        located = graph.locate(f, "体外寄生虫")
        self.assertEqual(located["start"], 151)
        self.assertEqual(located["occurrences"], [151, 199])
        self.assertLess(located["hops"][0], located["hops"][1])
        with self.assertRaises(ValueError):
            graph.locate(f, "不存在的实体")
        with self.assertRaises(ValueError):
            graph.locate(f, f["data"]["focus"]["expression"])

    def test_declared_controls_are_separate(self):
        controls = load(OUT / "probes/results.json")
        expected = {x["id"]: x for x in controls}
        for frame, req in probes.inputs(OUT, SAMPLE):
            key = frame["id"]
            self.assertEqual(req, load(OUT / "probes" / (key + ".request.json")))
            answer = load(OUT / "probes" / (key + ".answer.json"))
            self.assertTrue(
                structured.validate(
                    answer, req["response_format"]["json_schema"]["schema"]
                )
            )
            self.assertEqual(
                expected[key]["triples"],
                [
                    [r["subject"], r["predicate"], r["object"]]
                    for r in answer["relations"]
                ],
            )
            self.assertNotIn(key, {f["id"] for f in self.batch["frames"]})
        self.assertEqual(len(controls), 5)


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graphs, cls.sites, cls.plans, cls.logs = graph.assemble(OUT, SAMPLE)

    def test_replay_every_span(self):
        units = {u.code: u.text for u in read_units(SAMPLE.name, SAMPLE.read_bytes())}
        for name, g in self.graphs.items():
            self.assertEqual(g, load(OUT / (name + ".json")))
            nodes = {n["id"]: n for n in g["nodes"]}
            for e in g["edges"]:
                self.assertEqual(
                    e["property_status"] == "published", name == "published"
                )
                self.assertEqual(e["subject"], nodes[e["source"]]["name"])
                self.assertEqual(e["object"], nodes[e["target"]]["name"])
                ev = g["evidence"][e["evidence"]]
                for a in [
                    ev["sentence"],
                    ev["trigger"],
                    e["subject_span"],
                    e["object_span"],
                    *e["qualifiers"],
                ]:
                    self.assertEqual(
                        units[ev["unit"]][a["start"] : a["end"]], a["text"]
                    )
                if name == "preview":
                    self.assertEqual(e["mapping_status"], "not_published")
            with (OUT / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
                self.assertEqual(
                    [row["编号"] for row in csv.DictReader(f)],
                    [e["id"] for e in g["edges"]],
                )

    def test_comparison_cannot_create_edges(self):
        before = deepcopy(self.graphs)
        scored = report.score(self.sites, self.graphs, load(CHECK))
        self.assertEqual(before, self.graphs)
        self.assertEqual(scored["examples"]["hits"], 0)
        self.assertEqual(scored["published"]["expected"], 20)
        self.assertEqual(len(self.sites), 28)
        self.assertEqual(len(self.plans), 9)
        self.assertTrue(
            all(
                l["thinking"]
                and l["template_effort"] == "xhigh"
                and l["reasoning_effort"] == "xhigh"
                for l in self.logs
            )
        )
        self.assertTrue(
            all(
                l["usage"]["completion_tokens_details"]["reasoning_tokens"] > 0
                for l in self.logs
                if "error" not in l
            )
        )


if __name__ == "__main__":
    unittest.main()
