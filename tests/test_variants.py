"""이체자(간체·신자체·정자) 처리 테스트.  실행: python -m unittest discover -s tests"""

from __future__ import annotations

import unittest

from _fake_core import load

router = load("router")


def char(q):
    return router.lookup_hanja(q=q)["characters"][0]


class OrthodoxFallbackTest(unittest.TestCase):
    def test_simplified_shows_orthodox_entry(self):
        c = char("学")
        self.assertEqual((c["hanja"], c["hun"], c["eum"]), ("学", "배울", "학"))
        self.assertEqual(c["via"], {"char": "學", "kind": "간체·신자체"})

    def test_borrowed_entry_keeps_own_radical_and_strokes(self):
        # 实은 實의 훈·음을 빌리지만 부수·획수는 자기 값(8획)
        c, orth = char("实"), char("實")
        self.assertEqual(c["hun"], orth["hun"])
        self.assertEqual(c["strokes"], 8)
        self.assertNotEqual(c["strokes"], orth["strokes"])

    def test_japanese_new_form(self):
        c = char("実")
        self.assertEqual((c["eum"], c["via"]), ("실", {"char": "實", "kind": "신자체"}))

    def test_multiple_orthodox_first_with_entry(self):
        # 发 → 發·髮: 첫 번째 정자(發)로 대신 보여 주고 둘 다 이체자 줄에 표시
        c = char("发")
        self.assertEqual(c["via"]["char"], "發")
        self.assertEqual([v["char"] for v in c["variants"] if v["kind"] == "정자"], ["發", "髮"])

    def test_char_with_own_hun_is_not_replaced(self):
        # 円은 다듬은 사전에 자기 항목(훈 있음)이 있으므로 圓으로 바꾸지 않음
        c = char("円")
        self.assertNotIn("via", c)
        self.assertIn({"char": "圓", "kind": "정자"}, c["variants"])

    def test_orthodox_lists_its_variants(self):
        kinds = {v["char"]: v["kind"] for v in char("學")["variants"]}
        self.assertEqual(kinds.get("学"), "간체·신자체")
        self.assertEqual(kinds.get("斈"), "이체")
        self.assertNotIn("via", char("學"))


class SimplifiedCompoundTest(unittest.TestCase):
    def test_simplified_compound(self):
        self.assertEqual([c["word"] for c in router.lookup_hanja(q="实事求是")["compounds"]], ["實事求是"])

    def test_simplified_compound_in_sentence(self):
        self.assertIn("實事求是", [c["word"] for c in router.lookup_hanja(q="以实事求是为学")["compounds"]])

    def test_orthodox_text_unchanged(self):
        self.assertEqual([c["word"] for c in router.lookup_hanja(q="實事求是")["compounds"]], ["實事求是"])


class DictVariantsTest(unittest.TestCase):
    def test_dict_carries_variants(self):
        v = router.get_dict()["variants"]
        self.assertEqual(v["学"][0], "學")      # trad
        self.assertEqual(v["學"][2], "学")      # simp
        self.assertGreater(len(v), 5000)


if __name__ == "__main__":
    unittest.main()
