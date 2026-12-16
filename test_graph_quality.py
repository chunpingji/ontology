"""Regression cases for the graph rules. No dependency on a live workspace."""

import unittest
from collections import Counter

from backend import nlp
from backend.documents import SAMPLE, Unit, read_units
from backend.seed import catalog, concept


def record(word):
    return concept(word, word, "", "领域术语", word)


def extract(units, records=(), predicates=None, **kwargs):
    return nlp.graph("doc", units, records, predicates or list(nlp.RULES), **kwargs)


def triples(graph):
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    return [
        (names[r["subject"]], r["predicate"], names[r["object"]])
        for r in graph["relations"]
    ]


def paragraph(text):
    return [Unit("P0", "正文", text)]


def table(rows):
    return [
        Unit(f"T1R{r}C{c}", "表 1", value)
        for r, row in enumerate(rows, 1)
        for c, value in enumerate(row, 1)
        if value
    ]


class GraphQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.units = {u.code: u for u in read_units(SAMPLE.name, SAMPLE.read_bytes())}

    def test_open_extraction_preserves_raw_spans_and_optional_links(self):
        for text, expected in [
            ("产品A的成分中包含产品B。", ("产品A", "包含", "产品B")),
            ("产品 A 的成分中包含产品 B。", ("产品 A", "包含", "产品 B")),
            ("产品甲混合产品乙。", ("产品甲", "混合", "产品乙")),
            ("产品A由产品B进一步加工制得。", ("产品A", "加工制得", "产品B")),
            ("甲公司生产乙产品。", ("甲公司", "生产", "乙产品")),
            ("The robot lifts a box.", ("robot", "lifts", "box")),
            (
                "Product A may not contain product B.",
                ("Product A", "contain", "product B"),
            ),
        ]:
            with self.subTest(text=text):
                g = extract(paragraph(text), extraction_mode="open")
                self.assertEqual(triples(g), [expected])
                (r,) = g["relations"]
                self.assertEqual(
                    r["raw_predicate"], text[r["predicate_start"] : r["predicate_end"]]
                )
                self.assertEqual(r["extraction_method"], "open_ie")
                for m in g["mentions"]:
                    self.assertEqual(m["text"], text[m["start"] : m["end"]])
                if "may not" in text:
                    self.assertEqual((r["polarity"], r["modality"]), ("否定", "推测"))

    def test_code_lists_and_questions_are_not_assertions(self):
        records = [record("产品A"), record("产品B")]
        for text in (
            "产品A型号产品B。",
            "产品A不是产品B。",
            "产品A是否包含产品B？",
            "产品A包含产品B？",
            "Product A versus Product B.",
        ):
            with self.subTest(text=text):
                self.assertFalse(
                    extract(paragraph(text), records, extraction_mode="hybrid")[
                        "relations"
                    ]
                )
        for predicate, expected in (
            ("并不包含", "包含"),
            ("并未添加", "添加"),
            ("不含", "含"),
        ):
            g = extract(paragraph(f"产品A{predicate}产品B。"), extraction_mode="open")
            (r,) = g["relations"]
            self.assertEqual((r["raw_predicate"], r["polarity"]), (expected, "否定"))

    def test_hybrid_preserves_each_occurrence_but_never_duplicates_a_rule(self):
        records = [record("产品A"), record("产品B")]
        g = extract(
            paragraph("产品A包含产品B。产品A包含产品B。"),
            records,
            extraction_mode="hybrid",
        )
        self.assertEqual(
            [r["extraction_method"] for r in g["relations"]], ["rule", "rule"]
        )
        self.assertEqual([r["predicate_start"] for r in g["relations"]], [3, 12])
        for text in (
            "产品A和产品B。",
            "产品A以及产品B。",
            "产品A包含。产品B。",
            "5 拟开发产品 √",
        ):
            self.assertFalse(
                extract(paragraph(text), extraction_mode="hybrid")["relations"]
            )
        g = extract(
            [u for u in self.units.values() if u.code.startswith("T6R")],
            catalog(),
            extraction_mode="hybrid",
            open_ie_version="1",
        )
        self.assertFalse(g["relations"])
        self.assertEqual(len(g["table_observations"]), 42)

    def test_unmatched_types_keep_the_document_claim(self):
        p = dict(
            id="pr", name="含有成分", expressions=["包含"], object_type="ingredient"
        )
        ontology = {"version": 2, "predicates": [p]}
        units = paragraph("产品A可能不包含产品B。")
        for records in ([], [dict(record("产品B"), type_id="product")]):
            g = extract(units, records, extraction_mode="hybrid", ontology=ontology)
            (r,) = g["relations"]
            self.assertEqual((r["polarity"], r["modality"]), ("否定", "推测"))
            self.assertEqual(r["mapping_status"], "needs_review")
            self.assertIsNone(r["ontology_predicate"])
        g = extract(
            units,
            [dict(record("产品B"), type_id="ingredient")],
            extraction_mode="hybrid",
            ontology=ontology,
        )
        (r,) = g["relations"]
        self.assertEqual((r["ontology_predicate"], r["ontology_version"]), ("pr", 2))
        self.assertEqual(r["raw_predicate"], "包含")

        # Missing types cannot eliminate one possible sense of the same expression.
        ontology["predicates"].append(
            {"id": "other", "name": "包括", "expressions": ["包含"]}
        )
        for records in ([], [dict(record("产品B"), type_id="ingredient")]):
            g = extract(units, records, extraction_mode="open", ontology=ontology)
            (r,) = g["relations"]
            self.assertEqual(r["mapping_status"], "needs_review")
            self.assertIsNone(r["ontology_predicate"])
            self.assertEqual(r["raw_predicate"], "包含")

    def test_guidance_preserves_uncertainty_offsets_and_phrase_boundaries(self):
        p = {
            "id": "PR",
            "name": "组成",
            "expressions": ["包含", "is composed of", "composed of"],
            "zh": ["包含"],
            "en": ["is composed of", "composed of"],
        }
        ontology = {"schema": 1, "version": 1, "predicates": [p]}
        for text, raw, lang in [
            ("产品 A 的成分中包含产品 B。", "包含", "zh"),
            ("Product A is COMPOSED of Product B.", "is COMPOSED of", "en"),
            ("Product A is composed  of product B.", "is composed  of", "en"),
        ]:
            with self.subTest(text=text):
                g = extract(
                    paragraph(text), extraction_mode="hybrid", ontology=ontology
                )
                (r,) = g["relations"]
                self.assertEqual(r["extraction_method"], "ontology")
                self.assertEqual(
                    (r["raw_predicate"], r["mapping_language"]), (raw, lang)
                )
                self.assertEqual(text[r["predicate_start"] : r["predicate_end"]], raw)
        g = extract(
            paragraph("产品A可能不包含产品B。"),
            extraction_mode="ontology",
            ontology=ontology,
        )
        (r,) = g["relations"]
        self.assertEqual((r["polarity"], r["modality"]), ("否定", "推测"))
        for text in (
            "产品A包含产品B？",
            "产品A包含。产品B。",
            "产品A与产品B。",
            "产品A的包含率较低。",
        ):
            self.assertFalse(
                extract(paragraph(text), extraction_mode="ontology", ontology=ontology)[
                    "relations"
                ]
            )

    def test_open_coordinated_actions_keep_original_arguments(self):
        g = extract(
            paragraph("钩虫和吸虫还会吸附在肠壁，吸食动物血液。"),
            extraction_mode="open",
        )
        self.assertEqual(
            set(triples(g)),
            {
                (s, p, o)
                for s in ("钩虫", "吸虫")
                for p, o in [("吸附在", "肠壁"), ("吸食", "动物血液")]
            },
        )

    def test_p40_with_nested_terms_aliases_and_imported_duplicates(self):
        # Recreate the collisions in the later released snapshot.
        records = catalog()
        records[0]["forms"].extend(
            [{"text": text, "language": "中文"} for text in ("透皮", "促进剂")]
        )
        for text in ("透皮吸收促进剂", "经皮吸收"):
            records.append(dict(record(text), derived_from="candidate"))
        records.extend(
            record(t) for t in ["药物", "吸收", "药物的经皮吸收", "药物的经皮"]
        )
        unit = self.units["P40"]
        g = extract([unit], records)
        self.assertEqual(triples(g), [("透皮吸收促进剂", "用于促进", "经皮吸收")])
        (r,) = g["relations"]
        self.assertEqual((r["subject"], r["object"]), ("C-0107", "C-0018"))
        self.assertEqual((r["predicate_start"], r["predicate_end"]), (44, 47))
        m = {v["id"]: v for v in g["mentions"]}
        s, o = m[r["subject_mention"]], m[r["object_mention"]]
        self.assertEqual((s["start"], s["end"], o["start"], o["end"]), (37, 44, 50, 54))
        self.assertEqual(len(s["choices"]), 2)
        self.assertIn("吸收", {x["text"] for x in m.values()})
        self.assertEqual(g["evidence"][r["evidence"]]["text"], unit.text)
        # v1 retries preserve the historical assertion, with no mixed versions.
        old = extract([unit], records, ["用于促进"], rules_version="v1")
        self.assertIn(("吸收", "用于促进", "药物的经皮吸收"), triples(old))

    def test_ambiguity_must_not_fall_back_to_nested_term(self):
        records = [record(t) for t in ("蓝环风阀", "风阀", "叶片")]
        records.append(dict(record("蓝环风阀"), id="second", definition="另一种设备"))
        g = extract(paragraph("蓝环风阀包含叶片。"), records)
        self.assertFalse(g["relations"])
        self.assertEqual(g["nodes"][0]["type"], "待消歧")
        self.assertEqual(len(g["mentions"][0]["choices"]), 2)

    def test_abbreviation_evidence_and_negation(self):
        g = extract(paragraph("药代动力学（PK）。PK可能不包含血药浓度。"), catalog())
        self.assertEqual(triples(g), [("药代动力学", "包含", "血药浓度")])
        self.assertEqual(g["relations"][0]["polarity"], "否定")
        self.assertEqual(g["relations"][0]["modality"], "推测")
        self.assertFalse(extract(paragraph("PK包含血药浓度。"), catalog())["relations"])
        e = extract(
            paragraph("PK may not include blood concentration."),
            [record("PK"), record("blood concentration")],
        )
        self.assertEqual(len(e["relations"]), 1)
        self.assertEqual(e["relations"][0]["modality"], "推测")
        self.assertEqual(e["relations"][0]["polarity"], "否定")

    def test_predicate_boundaries_and_clause_scope(self):
        records = [
            record(t) for t in ("材料", "部件", "新部件", "附件", "促进剂", "抑制剂")
        ]
        for sentence in (
            "材料促进剂包括在内。",
            "材料抑制剂部件。",
            "材料不变，包含附件。",
            "材料包含。部件齐全。",
            "材料包含材料。",
        ):
            with self.subTest(sentence=sentence):
                self.assertFalse(extract(paragraph(sentence), records)["relations"])
        g = extract(paragraph("材料包括新部件、附件。"), records)
        self.assertEqual(
            triples(g), [("材料", "包含", "新部件"), ("材料", "包含", "附件")]
        )
        self.assertFalse(
            extract(paragraph("材料包括附件。"), records, ["抑制"])["relations"]
        )

    def test_comparison_keeps_all_coordinates_without_asserting_unknown_codes(self):
        units = [u for u in self.units.values() if u.code.startswith("T6R")]
        self.assertEqual(self.units["T6R1C3"].col_span, 6)
        g = extract(units, catalog(), open_ie_version="1")
        self.assertFalse(g["relations"])
        self.assertFalse(g["nodes"])
        cells = {ob["evidence"]: ob for ob in g["table_observations"]}
        self.assertEqual(len(cells), 42)
        self.assertEqual(
            Counter(g["evidence"][k]["text"] for k in cells), {"√": 29, "×": 13}
        )
        self.assertEqual(
            cells["doc/T6R7C2"]["column_headers"], ["doc/T6R1C2", "doc/T6R2C2"]
        )
        self.assertEqual(
            cells["doc/T6R7C8"]["column_headers"], ["doc/T6R1C3", "doc/T6R2C8"]
        )
        self.assertEqual(cells["doc/T6R7C8"]["row_headers"], ["doc/T6R7C1"])
        self.assertFalse(extract(units, catalog(), ["包含"])["relations"])

    def test_named_matrix_does_not_make_markers_entities(self):
        cells = table(
            [
                ["功能", "产品甲", "产品乙", "产品丙"],
                ["防水", "√", "×", "/"],
                ["5", "✓", "-", "—"],
            ]
        )
        g = extract(cells, [record("产品甲"), record("防水")])
        self.assertEqual(
            triples(g), [("产品甲", "功能", "防水"), ("产品乙", "功能", "防水")]
        )
        self.assertEqual([r["polarity"] for r in g["relations"]], ["肯定", "否定"])
        self.assertEqual(g["relations"][1]["evidence"], "doc/T1R2C3")
        self.assertEqual({n["name"] for n in g["nodes"]}, {"产品甲", "产品乙", "防水"})

    def test_named_entities_and_transposed_tables(self):
        rows = table(
            [
                ["序号", "名称", "成分", "规格", "用量"],
                ["5", "产品甲", "成分乙", "20 mg", "/"],
            ]
        )
        g = extract(rows, [record("产品甲"), record("成分乙")])
        self.assertEqual(
            triples(g), [("产品甲", "成分", "成分乙"), ("产品甲", "规格", "20 mg")]
        )
        self.assertIn("subject_mention", g["relations"][0])
        self.assertIn("object_mention", g["relations"][0])
        limited = extract(
            rows, [record("产品甲"), record("成分乙")], entity_types=["领域术语"]
        )
        self.assertEqual(triples(limited), [("产品甲", "成分", "成分乙")])
        self.assertNotIn("doc/T1R2C4", limited["evidence"])
        g = extract(table([["指标", "复方甲"], ["剂型", "片剂"], ["规格", "5 mg"]]))
        self.assertEqual(
            triples(g), [("复方甲", "剂型", "片剂"), ("复方甲", "规格", "5 mg")]
        )

    def test_explicit_merges_do_not_fill_unrelated_blanks(self):
        self.assertEqual(self.units["T5R2C1"].row_span, 3)
        cells = [
            Unit("T1R1C1", "", "名称", row_span=2),
            Unit("T1R1C2", "", "参数", col_span=2),
            Unit("T1R2C2", "", "重量"),
            Unit("T1R2C3", "", "材质"),
            Unit("T1R3C1", "", "产品甲", row_span=2),
            Unit("T1R3C2", "", "100 g"),
            Unit("T1R4C3", "", "钛合金"),
            Unit("T1R5C3", "", "不锈钢"),
        ]
        g = extract(cells)
        self.assertEqual(
            triples(g),
            [("产品甲", "参数 · 重量", "100 g"), ("产品甲", "参数 · 材质", "钛合金")],
        )
        self.assertIn("doc/T1R3C1", g["relations"][1]["context"])
        self.assertIn("doc/T1R1C2", g["relations"][1]["context"])
        self.assertIn("doc/T1R2C3", g["relations"][1]["context"])

    def test_numeric_values_need_an_explicit_unit_and_named_subject(self):
        g = extract(
            table(
                [
                    ["产品名称", "重量（mg）", "编号", "备注"],
                    ["产品甲", "5", "7", "8"],
                    ["2", "100", "8", "—"],
                ]
            )
        )
        self.assertEqual(triples(g), [("产品甲", "重量（mg）", "5 mg")])
        (r,) = g["relations"]
        self.assertEqual(g["evidence"][r["evidence"]]["text"], "5")
        self.assertIn("doc/T1R1C2", r["context"])

    def test_enumeration_and_intent_do_not_turn_plans_into_results(self):
        records = [
            record(x)
            for x in (
                "肠道寄生虫",
                "食欲下降",
                "腹泻",
                "精神差",
                "营养不良",
                "便血",
                "复方制剂",
                "猫体内外寄生虫感染",
            )
        ]
        g = extract([self.units[k] for k in ("P35", "P48")], records)
        self.assertEqual(
            [t[2] for t in triples(g) if t[1] == "导致"],
            ["食欲下降", "精神差", "营养不良", "腹泻", "便血"],
        )
        self.assertEqual(triples(g)[-1], ("复方制剂", "用于治疗", "猫体内外寄生虫感染"))
        self.assertEqual(g["relations"][-1]["modality"], "计划")
