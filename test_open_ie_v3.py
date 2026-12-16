"""Prose quality, identity, traceability and version isolation."""

import unittest
from copy import deepcopy

from backend import link_quality, nlp
from backend.documents import SAMPLE, Unit, read_units
from backend.seed import concept
from evaluate_p0 import labels, table_score
from evaluate_relations import score


def extract(*lines, records=(), version="3", document="d", mode="hybrid", **options):
    units = [Unit(f"P{i}", "正文", text) for i, text in enumerate(lines)]
    return nlp.graph(
        document,
        units,
        records,
        list(nlp.RULES),
        extraction_mode=mode,
        open_ie_version=version,
        **options,
    )


def record(key, word, kind="领域术语", aliases=()):
    return concept(
        key, word, "", kind, word, [{"text": x, "language": "中文"} for x in aliases]
    )


def links(g):
    nodes = {n["id"]: n for n in g["nodes"]}
    return [
        (nodes[r["subject"]]["name"], r["predicate"], nodes[r["object"]]["name"])
        for r in g["relations"]
    ]


class OpenIE3Tests(unittest.TestCase):
    def test_conflicting_alias_and_lexical_ambiguity(self):
        records = [
            record("route", "经皮给药", aliases=["滴剂", "浇泼剂"]),
            record("form", "滴剂", "剂型名称"),
            record("host", "猫体内外寄生虫", aliases=["寄生虫"]),
            record("generic", "寄生虫", "病原"),
            record("bare", "剂型"),
            record("specific", "剂型", "药学"),
            record("one", "同名概念", "类别甲"),
            record("two", "同名概念", "类别乙"),
        ]
        before = deepcopy(records)
        text = "滴剂，浇泼剂，寄生虫，剂型，同名概念。"
        g = extract(text, records=records)
        m = {m["text"]: m for m in g["mentions"]}
        self.assertEqual(m["滴剂"]["concept"], "form")
        self.assertEqual(m["浇泼剂"]["rejected_choices"], ["route"])
        self.assertIsNone(m["浇泼剂"]["concept"])
        self.assertEqual(m["寄生虫"]["concept"], "generic")
        self.assertEqual(m["剂型"]["concept"], "specific")
        self.assertCountEqual(m["剂型"]["choices"], ["bare", "specific"])
        self.assertIsNone(m["同名概念"]["concept"])
        self.assertEqual(len(link_quality.issues(records, g["mentions"])), 5)
        v2 = extract(text, records=records, version="2")
        self.assertEqual(
            next(m["concept"] for m in v2["mentions"] if m["text"] == "浇泼剂"), "route"
        )
        self.assertEqual(records, before)

    def test_speaker_and_product_do_not_collapse_into_class(self):
        records = [record("class", "复方制剂"), record("disease", "皮肤病")]
        g = extract(
            "我司计划研发一种新复方制剂，用于治疗皮肤病。",
            "我司拟开发EF滴剂。",
            records=records,
        )
        rels = {r["predicate"]: r for r in g["relations"]}
        use, plan = rels["用于治疗"], rels["研发"]
        self.assertEqual(plan["object"], use["subject"])
        self.assertEqual(use["reference"]["text"], "新复方制剂")
        self.assertEqual(use["modality"], "计划")
        self.assertNotEqual(use["subject"], "class")
        self.assertEqual(
            next(n["class_concept"] for n in g["nodes"] if n["id"] == use["subject"]),
            "class",
        )
        self.assertEqual(plan["subject"], rels["开发"]["subject"])
        other = extract("我司拟开发EF滴剂。", document="other")
        self.assertNotEqual(plan["subject"], other["relations"][0]["subject"])
        self.assertNotIn(
            "用于治疗",
            [
                r["predicate"]
                for r in extract(
                    "我司未研发新复方制剂，用于治疗皮肤病。", records=records
                )["relations"]
            ],
        )
        self.assertEqual(
            links(extract("本公司计划研制一种新制剂，用于预防皮肤病。"))[-1],
            ("新制剂", "用于预防", "皮肤病"),
        )

    def test_name_declaration_and_pronoun_preserve_both_spans(self):
        for lines in [
            ("通用名称：甲滴剂", "本品活性成分为A、B。"),
            ("通用名称：甲滴剂。本品活性成分为A、B。",),
        ]:
            g = extract(*lines)
            self.assertEqual(
                links(g), [("甲滴剂", "活性成分为", o) for o in ("A", "B")]
            )
            self.assertFalse(
                any(c["status"] == "pending" for c in g["relation_candidates"])
            )
            self.assertEqual(len({m["id"] for m in g["mentions"]}), len(g["mentions"]))
            self.assertEqual(len({r["subject"] for r in g["relations"]}), 1)
            r = g["relations"][0]
            self.assertEqual(r["context"], ["d/P0"] if len(lines) == 2 else [])
            self.assertEqual(
                next(
                    m["text"] for m in g["mentions"] if m["id"] == r["subject_mention"]
                ),
                "本品",
            )
            self.assertEqual(r["reference"]["evidence"], "d/P0")
            self.assertEqual(r["reference"]["text"], "甲滴剂")
            for m in g["mentions"]:
                self.assertEqual(
                    g["evidence"]["d/" + m["unit"]]["text"][m["start"] : m["end"]],
                    m["text"],
                )

    def test_no_guessing_across_boundaries_or_ambiguous_values(self):
        for lines in [
            ("本品成分为A。",),
            ("产品名称：甲滴剂和乙滴剂", "本品成分为A。"),
            ("产品名称：甲滴剂", "产品名称：乙滴剂", "本品成分为A。"),
            ("产品名称：甲滴剂", "第二章", "本品成分为A。"),
            ("产品名称：甲滴剂", "若获批，本品成分为A。"),
            ("产品名称：甲滴剂", "本品成分为A或B。"),
            ("产品名称：甲滴剂", "本品成分为……"),
            ("产品名称：甲滴剂", "本品成分为A吗？"),
            ("产品甲成分为A或B。",),
            ("我司开发的本品不涉及侵权问题。",),
        ]:
            self.assertFalse(extract(*lines)["relations"], lines)
        pending = extract("我司开发的本品不涉及侵权问题。")["relation_candidates"]
        self.assertTrue(
            any(
                r["status"] == "pending"
                and r["stage"] == "reference"
                and r["polarity"] == "否定"
                for r in pending
            )
        )
        rows = extract("若获批，产品甲剂型为滴剂。")["relation_candidates"]
        self.assertTrue(
            any(r.get("condition", {}).get("text") == "若获批" for r in rows)
        )

    def test_scope_numbers_and_no_implicit_facts(self):
        g = extract(
            "制剂给药周期多为1个月。",
            "我司拟将剂型设计为外用滴剂。",
            "产品甲不涉及专利侵权风险。",
        )
        period, design, legal = g["relations"]
        self.assertEqual(
            (period["measurements"][0]["unit"], period["qualifiers"][0]["text"]),
            ("个月", "多"),
        )
        self.assertEqual(design["modality"], "计划")
        self.assertEqual(legal["polarity"], "否定")
        for text in [
            "制剂给药周期多为。",
            "制剂给药周期为3。",
            "给药周期目标为。",
            "制剂给药周期为3周吗？",
            "如果批准，我司将剂型设计为滴剂。",
            "若材料齐备，产品甲给药周期为2周。",
            "未发现相关证据，所有致突变性试验均为阴性结果。",
        ]:
            self.assertFalse(extract(text)["relations"], text)
        self.assertFalse(extract("制剂给药周期多为1个月。", version="2")["relations"])
        self.assertFalse(extract("制剂给药周期多为1个月。", mode="rules")["relations"])

    def test_trials_have_occurrence_specific_identity(self):
        g = extract(
            "4种致突变性试验结果均为阴性。",
            "所有致突变性试验均为阴性结果。",
            records=[record("t", "致突变性试验", "试验项目")],
        )
        a, b = g["relations"]
        self.assertNotEqual(a["subject"], b["subject"])
        self.assertEqual([r["qualifiers"][0]["text"] for r in (a, b)], ["4种", "所有"])
        self.assertEqual([r["polarity"] for r in (a, b)], ["肯定", "肯定"])
        self.assertEqual(len([m for m in g["mentions"] if m["concept"] == "t"]), 2)

    def test_conjunction_and_enumeration(self):
        g = extract(
            "研究较多的剂型有滴剂、浇泼剂、喷剂等。",
            "计算参数包括温度、湿度、转速、压力和风速等。",
        )
        self.assertEqual(
            [obj for _, _, obj in links(g)],
            ["滴剂", "浇泼剂", "喷剂", "温度", "湿度", "转速", "压力", "风速"],
        )
        self.assertTrue(
            all(r["qualifiers"][0]["text"] == "研究较多的" for r in g["relations"][:3])
        )
        self.assertFalse(extract("主要设备包括水泵和风机吗？")["relations"])
        self.assertFalse(extract("若符合要求，计算参数包括温度和湿度。")["relations"])
        self.assertEqual(
            links(extract("产品甲成分为A和B。")),
            [("产品甲", "成分为", "A"), ("产品甲", "成分为", "B")],
        )
        self.assertFalse(extract("产品甲组分为A或B。")["relations"])

    def test_real_sample_layout_and_annotation_bounds(self):
        units = read_units(SAMPLE.name, SAMPLE.read_bytes())
        sample = [
            u
            for u in units
            if u.code.startswith(("T3R", "T5R", "T6R"))
            or u.code in ("P62", "P78", "P82")
        ]
        g = nlp.graph(
            "doc", sample, [], ["表格属性"], extraction_mode="open", corpus_version="cv"
        )
        self.assertEqual(table_score(g, units, "cv")["recall"], "25/25")
        g["relations"][0]["predicate_evidence"] = []
        self.assertEqual(table_score(g, units, "cv")["recall"], "24/25")
        self.assertEqual(score(g, units, labels())["recall"], "0/51")
