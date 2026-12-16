import math
import unittest

import spacy
from spacy.tokens import Doc

from term_pipeline import rank_corpus


class ChineseMentionTests(unittest.TestCase):
    def test_inside_token_and_overlapping_sources(self):
        nlp = spacy.blank("zh")
        extract = nlp.add_pipe("domain_terms", config={"score_document": False})
        # Supply both segmentations explicitly to exercise the character-offset boundary.
        docs = []
        for subject in ("该控制器", "控制器"):
            doc = Doc(
                nlp.vocab, words=[subject, "工作", "。"], spaces=[False] * 3,
                pos=["NOUN", "VERB", "PUNCT"], sent_starts=[True, False, False],
            )
            docs.append(extract(doc))
        self.assertIsNone(docs[0].char_span(1, 4))
        self.assertIn("控制器", [span.text for span in docs[1].spans["term_candidates"]])
        for algorithm in ("cvalues", "combo_basic"):
            with self.subTest(algorithm=algorithm):
                rows = rank_corpus(zip(docs, ("inside", "aligned")), algorithm)
                row = next(row for row in rows if row["term"] == "控制器")
                self.assertEqual((row["matches"], row["matched_docs"], row["jieba_docs"]), (2, 2, 2))
                self.assertEqual(row["example"], {"doc": "inside", "start": 1, "end": 4})
                self.assertEqual(docs[0].text[1:4], row["term"])


class AssayRoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlp = spacy.load("zh_core_web_sm")
        cls.nlp.add_pipe("zh_assay_roles")
        cls.extract = cls.nlp.add_pipe("domain_terms", config={"score_document": False})

    def test_coordinated_names_and_cvalues(self):
        text = "在小鼠淋巴瘤胸苷激酶位点试验和体内微核试验中无诱导突变。"
        long_name, short_name = text[1:14], text[15:21]
        with self.nlp.select_pipes(disable=["zh_assay_roles"]):
            baseline = self.nlp(text)
        before = {r["term"]: r for r in rank_corpus([(baseline, "before")])}
        self.assertNotIn(long_name, before)
        self.assertIn(short_name, before)

        doc = self.nlp(text)
        after = {r["term"]: r for r in rank_corpus([(doc, "after")])}
        for name, expected, words in (
            (long_name, [("小鼠", "对象"), ("淋巴瘤胸苷激酶位点", "目标"), ("试验", "项目")], 6),
            (short_name, [("体内", "条件"), ("微核", "目标"), ("试验", "项目")], 3),
        ):
            row = after[name]
            roles = row["example"]["roles"]
            self.assertEqual([(p["text"], p["label"]) for p in roles], expected)
            self.assertEqual("".join(text[p["start"]:p["end"]] for p in roles), name)
            self.assertEqual(row["matches"], 1)
            self.assertAlmostEqual(row["pyate_score"], math.log2(words + 0.01))

        combined = rank_corpus([(baseline, "before"), (doc, "after")])
        short = next(r for r in combined if r["term"] == short_name)
        self.assertEqual(short["matches"], 2)
        self.assertEqual(short["example"]["doc"], "after")

    def test_new_combinations_and_false_boundaries(self):
        text = ("实施大鼠骨髓微核试验，另做体外染色体畸变试验。"
                "小鼠取样后进行了体内微核试验。抗体内化位点试验。"
                "小鼠进行了染色体畸变试验。试验方法及结果汇总如下。")
        doc = self.nlp(text)
        names = [text[m["start"]:m["end"]] for m in doc._.assay_mentions]
        self.assertEqual(names, ["大鼠骨髓微核试验", "体外染色体畸变试验", "体内微核试验"])

    def test_character_offsets_inside_tokens(self):
        doc = Doc(self.nlp.vocab, words=["在体内", "微核", "试验中"], spaces=[False] * 3,
                  pos=["NOUN", "ADJ", "NOUN"], sent_starts=[True, False, False])
        self.assertIsNone(doc.char_span(1, 7))
        self.nlp.get_pipe("zh_assay_roles")(doc)
        self.extract(doc)
        row = next(r for r in rank_corpus([(doc, "fused")]) if r["term"] == "体内微核试验")
        self.assertEqual((row["example"]["start"], row["example"]["end"], row["matches"]), (1, 7, 1))
        self.assertAlmostEqual(row["pyate_score"], math.log2(3.01))


if __name__ == "__main__":
    unittest.main()
