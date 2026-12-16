"""Versioned regression checks against source offsets, never a live database."""

from collections import Counter
import unittest

from backend import nlp
from backend.documents import SAMPLE, Unit, read_units
from backend.seed import concept


def parse(units, records=(), **kwargs):
    return nlp.graph(
        "doc",
        units,
        records,
        kwargs.pop("predicates", list(nlp.RULES)),
        extraction_mode="hybrid",
        open_ie_version=kwargs.pop("open_ie_version", "2"),
        corpus_version="CV-1",
        **kwargs,
    )


def paragraph(t):
    return [Unit("P0", "正文", t)]


def assertions(g):
    names = {n["id"]: n["name"] for n in g["nodes"]}
    return [
        (names[r["subject"]], r["predicate"], names[r["object"]])
        for r in g["relations"]
    ]


class OpenIE2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.units = read_units(SAMPLE.name, SAMPLE.read_bytes())
        cls.sample = parse(
            [
                u
                for u in cls.units
                if u.code
                in (
                    "P33",
                    "P35",
                    "P53",
                    "P61",
                    "P66",
                    "P87",
                    "P126",
                    "P128",
                    "P78",
                    "P82",
                )
                or u.code.startswith(("T3R", "T5R", "T6R", "T7R"))
            ]
        )

    def test_matrix_and_row_codes_survive_without_external_semantics(self):
        g = self.sample
        codes = {m["unit"]: m for m in g["mentions"] if m.get("local_code")}
        self.assertEqual(
            len({codes[c]["node"] for c in ("T3R1C2", "T5R2C2", "T6R2C2", "T7R3C2")}), 4
        )
        self.assertEqual(codes["T6R2C5"]["original"], "D ")
        comparison = [r for r in g["relations"] if r["evidence"].startswith("doc/T6R")]
        self.assertEqual(len(comparison), 7)
        for index, letter in enumerate("ABCDEFG"):
            for cell, table in (
                (f"T5R{index + 2}C2", "T5"),
                (f"T6R2C{index + 2}", "T6"),
            ):
                m = codes[cell]
                self.assertEqual(
                    (m["text"], m["node"]), (letter, f"CV-1/{table}/{letter}")
                )
                self.assertIsNone(m["concept"])
                self.assertFalse(m["choices"])
            (classification,) = [
                r
                for r in g["relations"]
                if r["subject"] == f"CV-1/T5/{letter}" and r["predicate"] == "分类"
            ]
            self.assertEqual(
                g["evidence"][classification["evidence"]]["text"],
                "ZL类" if index < 3 else "NZ类",
            )
            self.assertEqual(classification["predicate_evidence"], ["doc/T5R1C1"])
            self.assertIn("doc/P78", classification["context"])
            self.assertEqual(classification["predicate_source"], "header")
            (status,) = [r for r in comparison if r["subject"] == f"CV-1/T6/{letter}"]
            self.assertEqual(status["predicate_source"], "structure")
            self.assertIsNone(status["raw_predicate"])
            self.assertEqual(
                status["context"], ["doc/P82", "doc/T6R1C3" if index else "doc/T6R1C2"]
            )
            self.assertEqual(
                g["evidence"][status["object"]]["text"],
                "国内上市产品" if index else "拟开发产品",
            )
        cells = {
            r["evidence"]: r
            for r in g["table_observations"]
            if r["evidence"].startswith("doc/T6R")
        }
        self.assertEqual(
            Counter(g["evidence"][key]["text"] for key in cells), {"√": 29, "×": 13}
        )
        cell = cells["doc/T6R7C2"]
        self.assertEqual(cell["column_headers"], ["doc/T6R1C2", "doc/T6R2C2"])
        self.assertEqual(cell["row_headers"], ["doc/T6R7C1"])
        self.assertFalse(any(r["evidence"] in cells for r in g["relations"]))
        self.assertFalse(any(n["name"] in {"√", "×", "/", "5"} for n in g["nodes"]))
        (ld,) = [r for r in g["relations"] if r["evidence"] == "doc/T5R2C3"]
        self.assertEqual(
            [
                (m["scope"], m["operator"], m["value"], m["unit"])
                for m in ld["measurements"]
            ],
            [("经口", ">", "2000", "mg/kg"), ("经皮", ">", "2000", "mg/kg")],
        )

    def test_priority_over_alias_and_independent_switches(self):
        rec = concept("bio", "生物利用度", "F", "药代指标", "生物利用度")
        cells = [u for u in self.units if u.code.startswith(("T5R", "T6R"))]
        for opts in ({}, {"predicates": []}):
            g = parse(
                cells,
                [rec],
                ontology={
                    "version": 3,
                    "predicates": [
                        {"id": "x", "expressions": ["产品状态"], "name": "状态"}
                    ],
                },
                **opts,
            )
            self.assertEqual(len([m for m in g["mentions"] if m.get("local_code")]), 14)
            self.assertFalse(
                any(m["concept"] for m in g["mentions"] if m["text"] == "F")
            )
            self.assertFalse(any(r["ontology_predicate"] for r in g["relations"]))
            if opts:
                self.assertFalse(g["relations"])
        past = parse(cells, [rec], open_ie_version="1")
        self.assertFalse(past["relations"])
        self.assertNotIn("relation_candidates", past)
        self.assertFalse(any(m["text"] == "F" for m in past["mentions"]))
        self.assertEqual(len(past["table_observations"]), 63)
        g = parse(
            [
                Unit(f"T9R{i}C1", "表", t)
                for i, t in enumerate(["单位", "A", "F", "G", "kg", "1", "√", "×"], 1)
            ],
            [rec],
        )
        self.assertFalse(any(m.get("local_code") for m in g["mentions"]))
        self.assertFalse(g["relations"])

    def test_character_offsets_and_restricted_inheritance(self):
        g = self.sample
        triples = assertions(g)
        for noun in ("虱", "蚤", "蜱虫"):
            self.assertEqual(triples.count((noun, "叮咬", "皮肤")), 1)
        self.assertIn(("体外寄生虫的活动", "产生刺激", "皮肤"), triples)
        self.assertNotIn(("蠕形螨", "挖掘", "繁殖"), triples)
        for s in ("蠕形螨", "耳螨"):
            action = g["relations"][triples.index((s, "挖掘", "隧道"))]
            self.assertEqual(action["qualifiers"][0]["text"], "在皮下组织中")
        self.assertIn(("幼虫", "进入至", "肺部"), triples)
        inherited = g["relations"][triples.index(("幼虫", "引起", "肺部感染"))]
        self.assertTrue(inherited["inherited"])
        adv = g["relations"][triples.index(("滴剂", "具有", "优势"))]
        self.assertEqual(adv["qualifiers"][0]["text"], "一定的")
        for text in [
            "幼虫未进入至肺部，引起肺部感染。",
            "幼虫可能进入至肺部，引起肺部感染。",
            "幼虫进入至肺部。引起肺部感染。",
            "幼虫拟进入至肺部，引起肺部感染。",
        ]:
            self.assertNotIn(
                ("幼虫", "引起", "肺部感染"), assertions(parse(paragraph(text)))
            )
        for text in [
            "其活性成分包括……",
            "5 拟开发产品 √",
            "幼虫是否进入至肺部？",
            "没有研究表明原料甲进入至产品乙。",
        ]:
            self.assertFalse(parse(paragraph(text))["relations"], text)

    def test_uncertain_facts_never_become_unconditional_claims(self):
        g = self.sample
        cs = [c for c in g["relation_candidates"] if c["status"] == "pending"]
        self.assertEqual(
            [c["object"]["text"] for c in cs if c["unit"] == "P66"], ["A", "B"]
        )
        (neg,) = [c for c in cs if c["stage"] == "observation"]
        self.assertEqual(
            (neg["polarity"], neg["object"]["text"]), ("否定", "大鼠死亡现象")
        )
        self.assertIn("subject", neg["missing"])
        cond = [c for c in cs if c["stage"] == "condition"]
        self.assertEqual(
            [c["condition"]["measurement"]["value"] for c in cond], ["60", "100"]
        )
        self.assertTrue(
            all(
                c["modality"] == "条件"
                and c["condition"]["measurement"]["operator"] == ">"
                and c["condition"]["measurement"]["unit"] == "mg/kg/天"
                for c in cond
            )
        )
        self.assertFalse(
            any(
                r["evidence"] in {"doc/P66", "doc/P126", "doc/P128"}
                for r in g["relations"]
            )
        )
        self.assertTrue(
            any(
                c["unit"] == "P53"
                and c["stage"] == "missing_object"
                and not c["object"]
                for c in g["relation_candidates"]
            )
        )
        g = parse(paragraph("如果材料受潮，产品A包含产品B。"))
        self.assertFalse(g["relations"])
        self.assertTrue(
            any(
                c.get("condition", {}).get("text") == "如果材料受潮"
                for c in g["relation_candidates"]
            )
        )
        self.assertEqual(
            assertions(parse(paragraph("产品甲成分为A、B。"))),
            [("产品甲", "成分为", "A"), ("产品甲", "成分为", "B")],
        )

    def test_diagnostic_provenance_and_overlap(self):
        g = self.sample
        cs = g["relation_candidates"]
        self.assertEqual(
            {c["relation"] for c in cs if c["status"] == "accepted"},
            {r["id"] for r in g["relations"]},
        )
        self.assertTrue(any(c["stage"] == "subject_phrase" for c in cs))
        for c in cs:
            self.assertEqual(c["corpus_version"], "CV-1")
            text = g["evidence"][c["evidence"]]["text"]
            if "predicate_start" in c:
                self.assertEqual(
                    text[c["predicate_start"] : c["predicate_end"]], c["predicate"]
                )
            for span in (
                c["subject"],
                c["object"],
                c.get("condition"),
                *c.get("qualifiers", []),
                *c.get("measurements", []),
            ):
                if span:
                    source = g["evidence"][span.get("evidence", c["evidence"])]["text"]
                    self.assertEqual(source[span["start"] : span["end"]], span["text"])
        records = [concept(t, t, "", "产品", t) for t in ["产品A", "产品B"]]
        g = parse(paragraph("产品A包含产品B。产品A包含产品B。"), records)
        self.assertEqual(len(g["relations"]), 2)
        self.assertTrue(
            all({"规则", "开放抽取"} <= set(r["sources"]) for r in g["relations"])
        )
        for r in g["relations"]:
            self.assertEqual(len(r["sources"]), len(set(r["sources"])))
        self.assertEqual(
            len(
                {
                    c["predicate_start"]
                    for c in g["relation_candidates"]
                    if c["status"] == "accepted"
                }
            ),
            2,
        )

    def test_second_segmentation_and_english_compounds(self):
        units = [
            u for u in self.units if u.code in {"P37", "P48", "P51", "P53", "P100"}
        ]
        g = parse(units)
        facts = assertions(g)
        for triple in [("我司", "研发", "新复方制剂"), ("我司", "开发", "EF滴剂")]:
            self.assertEqual(g["relations"][facts.index(triple)]["modality"], "计划")
        self.assertNotIn(("我司", "开发", "目标"), facts)
        self.assertIn(("代表产品", "来源于", "国外知名动保企业"), facts)
        self.assertEqual(
            g["relations"][facts.index(("化学成分", "满足", "多虫谱需求"))]["polarity"],
            "否定",
        )
        g = parse(
            paragraph(
                "The controller adjusts the variable-speed fan to maintain the supply air temperature."
            )
        )
        self.assertEqual(
            assertions(g), [("controller", "adjusts", "variable-speed fan")]
        )
        self.assertEqual(
            g["relations"][0]["qualifiers"][0]["text"],
            "to maintain the supply air temperature",
        )

    def test_graph_evaluation_requires_offsets_and_condition(self):
        from evaluate_relations import score

        text = "剂量超过5mg，会引起变化。"
        units = paragraph(text)
        labels = [
            {
                "unit": "P0",
                "excerpt": text,
                "pending": [
                    [
                        "剂量",
                        "引起",
                        "变化",
                        {"condition": "剂量超过5mg", "modality": "条件"},
                    ]
                ],
            }
        ]
        g = parse(units)
        self.assertEqual(score(g, units, labels)["review_recall"], "1/1")
        self.assertFalse(g["relations"])
        next(c for c in g["relation_candidates"] if c["status"] == "pending").pop(
            "condition"
        )
        self.assertEqual(score(g, units, labels)["review_recall"], "0/1")
