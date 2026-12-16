import gzip
import tempfile
import unittest
from pathlib import Path

import spacy
from spacy.tokens import Doc

from term_pipeline import add_term_pipeline, rank_corpus
from term_structure import TermLexicon


LEXICONS = Path(__file__).parent / "lexicons"


class DomainStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.zh = spacy.load("zh_core_web_sm")
        add_term_pipeline(cls.zh, lexicons=[LEXICONS / "THUOCL_medical.txt", LEXICONS / "pk-aliases-zh.txt"],
                          assay_roles=True, score_document=False)
        cls.en = spacy.load("en_core_web_sm")
        add_term_pipeline(cls.en, lexicons=[LEXICONS / "mesh-pk-en.txt"], score_document=False)

    def test_chinese_known_word_and_new_compounds(self):
        text = "后续可通相关药代动力学试验、II期和III期临床试验验证。比较清除率（游离药物）。"
        doc = self.zh(text)
        self.assertEqual(doc.text, text)
        self.assertEqual([(t.text, t.pos_) for t in doc if "药代" in t.text], [("药代动力学", "NOUN")])
        for algorithm in ("cvalues", "combo_basic"):
            rows = {r["term"]: r for r in rank_corpus([(doc, "zh")], algorithm)}
            self.assertNotIn("药代动力学", rows)
            self.assertNotIn("动力学试验", rows)
            for term, direction in (("药代动力学试验", "pre"), ("清除率（游离药物）", "post")):
                row = rows[term]
                ex = row["example"]
                self.assertEqual(row["matches"], 1)
                self.assertEqual(ex["structure"]["direction"], direction)
                self.assertEqual(text[ex["start"]:ex["end"]], term)
        lexicon = self.zh.get_pipe("term_lexicon")
        self.assertFalse(lexicon.contains("药代"))
        self.assertFalse(lexicon.contains("药代动力学试验"))
        self.assertTrue(lexicon.contains("药代动力学"))

    def test_chinese_misaligned_tokens_and_role_compatibility(self):
        doc = Doc(self.zh.vocab, words=["研究药", "代动力学模", "型"], spaces=[False] * 3)
        self.zh.get_pipe("term_lexicon")(doc)
        self.assertEqual([t.text for t in doc], ["研究", "药代动力学", "模", "型"])
        self.assertEqual(doc.text, "研究药代动力学模型")
        self.assertTrue((doc.to_array("HEAD") == 0).all())
        parsed = self.zh("体外寄生虫病：")
        self.assertTrue(all(t.dep_ for t in parsed))
        self.assertTrue(all(any(a.dep_ == "ROOT" for a in [t, *t.ancestors]) for t in parsed))
        text = "在小鼠淋巴瘤胸苷激酶位点试验和体内微核试验中无诱导突变。"
        rows = rank_corpus([(self.zh(text), "roles")])
        name = next(r for r in rows if r["term"] == "小鼠淋巴瘤胸苷激酶位点试验")
        self.assertEqual("".join(p["text"] for p in name["example"]["roles"]), name["term"])
        self.assertEqual(name["matches"], 1)

    def test_english_pre_post_and_combined(self):
        text = ("We estimated apparent volume of distribution and systemic bioavailability. "
                "The dose for each patient was recorded.")
        rows = {r["term"]: r for r in rank_corpus([(self.en(text), "en")])}
        self.assertNotIn("bioavailability", rows)
        for term, direction, head in (("systemic bioavailability", "pre", "bioavailability"),
                                      ("volume of distribution", "post", "volume"),
                                      ("apparent volume of distribution", "both", "volume")):
            ex = rows[term]["example"]
            self.assertEqual((ex["structure"]["direction"], ex["structure"]["head"]["text"]), (direction, head))
            self.assertEqual(text[ex["start"]:ex["end"]], term)
            self.assertEqual(rows[term]["matches"], 1)
        self.assertFalse(any(r["term"] == "dose for each patient" and "structure" in r["example"] for r in rows.values()))

    def test_mesh_xml_gzip_forms_and_boundaries(self):
        xml = (b"<DescriptorRecordSet><DescriptorRecord><DescriptorName><String>Area Under Curve</String></DescriptorName>"
               b"<ConceptList><Concept><TermList><Term><String>AUC</String></Term></TermList></Concept></ConceptList>"
               b"</DescriptorRecord></DescriptorRecordSet>")
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("desc.xml", xml), ("desc.gz", gzip.compress(xml))):
                path = Path(tmp, name)
                path.write_bytes(data)
                vocab = TermLexicon([path])
                text = "xarea under curve; area  under curve; AUC; auc; area\nunder curve"
                self.assertEqual([text[a:b] for a, b, _ in vocab.matches(text)], ["area  under curve", "AUC"])


if __name__ == "__main__":
    unittest.main()
