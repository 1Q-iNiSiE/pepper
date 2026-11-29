"""router.py 백엔드 조회 동작 테스트.  실행: python -m unittest discover -s tests"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from _fake_core import ROOT, load

router = load("router")
DB = json.loads((ROOT / "data" / "hanja_db.json").read_text(encoding="utf-8"))
EXT_PATH = ROOT / "data" / "hanja_ext.sqlite3"


def ext_one(sql: str, *params):
    with closing(sqlite3.connect(EXT_PATH)) as db:
        return db.execute(sql, params).fetchone()


def ext_has_char(ch: str) -> bool:
    return ext_one("SELECT 1 FROM chars WHERE hanja = ?", ch) is not None


class LookupTest(unittest.TestCase):
    def test_single_char(self):
        res = router.lookup_hanja(q="實")
        self.assertEqual(res["cjk_count"], 1)
        self.assertEqual(res["characters"][0]["eum"], "실")
        self.assertIn("query=%E5%AF%A6", res["naver_url"])

    def test_compatibility_ideograph_is_normalized(self):
        # U+F914(호환용 樂) → U+6A02(樂). HWP/LaTeX PDF에서 흔히 나오는 경우
        compat = "樂"
        self.assertNotEqual(compat, "樂")
        res = router.lookup_hanja(q=compat)
        self.assertEqual(res["characters"][0]["hanja"], "樂")
        self.assertNotEqual(res["characters"][0]["eum"], "-")

    def test_exact_compound(self):
        res = router.lookup_hanja(q="實事求是")
        self.assertEqual(res["compounds"][0]["reading"], "실사구시")
        self.assertEqual(len(res["characters"]), 4)

    def test_compound_inside_sentence(self):
        res = router.lookup_hanja(q="以實事求是爲")
        self.assertIn("實事求是", [c["word"] for c in res["compounds"]])

    def test_non_cjk_text_is_ignored(self):
        res = router.lookup_hanja(q="abc 가나다")
        self.assertEqual(res["cjk_count"], 0)
        self.assertEqual(res["characters"], [])
        self.assertEqual(res["compounds"], [])

    def test_unknown_char_falls_back(self):
        # 다듬은 사전에도 확장 사전에도 없는 통합 한자 → 네이버 안내용 대체 항목
        ch = next(chr(c) for c in range(0x4E00, 0x9FFF)
                  if chr(c) not in DB["characters"] and not ext_has_char(chr(c)))
        res = router.lookup_hanja(q=ch)
        self.assertEqual(res["characters"][0]["hanja"], ch)
        self.assertEqual(res["characters"][0]["eum"], "-")


class ExtendedDictTest(unittest.TestCase):
    """data/hanja_ext.sqlite3 (tools/build_dict.py 생성)"""

    def test_extended_char(self):
        # 다듬은 사전에 없는 희귀자: libhangul 음 + Unihan 부수·획수
        self.assertNotIn("賟", DB["characters"])
        ch = router.lookup_hanja(q="賟")["characters"][0]
        self.assertEqual((ch["eum"], ch["radical"], ch["strokes"], ch["level"]), ("전", "貝 (조개 패)", 15, "확장"))

    def test_curated_radical_gets_name(self):
        # 다듬은 사전에 이름 없이 '人'만 있던 부수 → '人 (사람 인)'
        ch = router.lookup_hanja(q="以")["characters"][0]
        self.assertIn("(", ch["radical"])
        self.assertTrue(ch["radical"].startswith("人"))

    def test_curated_values_win(self):
        # 다듬은 사전에 이름 있는 부수와 획수가 있으면 Unihan 값으로 덮어쓰지 않음
        ch = router.lookup_hanja(q="體")["characters"][0]
        self.assertEqual((ch["radical"], ch["strokes"]), (DB["characters"]["體"]["radical"], DB["characters"]["體"]["strokes"]))

    def test_longest_match_segmentation(self):
        res = router.lookup_hanja(q="音樂과 快樂")
        self.assertEqual([(c["word"], c["reading"]) for c in res["compounds"]], [("音樂", "음악"), ("快樂", "쾌락")])

    def test_dueum_alias_removed(self):
        # libhangul의 '녀자/여자' → 두음법칙 적용형만
        res = router.lookup_hanja(q="女子")
        self.assertEqual(res["compounds"][0]["reading"], "여자")

    def test_admin_place_name_is_tagged(self):
        # 행정구역형 지명(3자 이상, 洞·面 등으로 끝남)은 '지명' 꼬리표 + 일반어처럼 끊어 읽음
        res = router.lookup_hanja(q="一山洞人")
        self.assertEqual([(c["word"], c["category"]) for c in res["compounds"]], [("一山洞", "지명")])

    def test_weak_place_name_not_tagged(self):
        # libhangul에서 '지명'으로 표시됐지만 일반어와 겹치는 2자 단어(上面)는 꼬리표 없음
        self.assertEqual(ext_one("SELECT note FROM compounds WHERE word = '上面'")[0], "지명")
        res = router.lookup_hanja(q="上面")
        self.assertEqual(res["compounds"][0]["category"], "")

    def test_weak_place_name_yields_to_other_word(self):
        # 같은 위치에서 시작하는 다른 단어가 있으면 약한 지명은 양보 (中央 → 中央集權)
        self.assertEqual(ext_one("SELECT note FROM compounds WHERE word = '中央'")[0], "지명")
        res = router.lookup_hanja(q="中央集權")
        self.assertEqual(res["compounds"][0]["word"], "中央集權")

    def test_libhangul_notes_other_than_place_are_hidden(self):
        # 朝鮮의 libhangul 메모 '조선민주주의인민공화국'은 한국학 문맥에서 오해를 부르므로 숨김
        self.assertEqual(ext_one("SELECT note FROM compounds WHERE word = '朝鮮'")[0], "조선민주주의인민공화국")
        c = router.lookup_hanja(q="朝鮮後期")["compounds"][0]
        self.assertEqual((c["word"], c["meaning"], c["category"]), ("朝鮮", "", ""))
        self.assertFalse(any(k.startswith("_") for k in c))

    def test_search_by_compound_reading(self):
        res = router.search_hanja(q="부활")
        self.assertIn("復活", [c["word"] for c in res["compounds"]])

    def test_search_extended_char_by_eum(self):
        res = router.search_hanja(q="전")
        self.assertTrue(any(c["hanja"] == "賟" for c in router.search_hanja(q="賟")["characters"]))
        self.assertTrue(res["characters"])


class SearchTest(unittest.TestCase):
    def test_search_by_eum(self):
        res = router.search_hanja(q="실")
        self.assertIn("實", [c["hanja"] for c in res["characters"]])

    def test_eum_match_ranks_before_meaning_match(self):
        # '감'을 검색하면 음이 '감'인 글자가 먼저, 뜻풀이에만 '감'이 들어간 글자(校 등)는 뒤로
        chars = router.search_hanja(q="감")["characters"]
        self.assertTrue(chars)
        rank = [router._char_rank(c, "감") for c in chars]
        self.assertEqual(rank, sorted(rank))
        self.assertLessEqual(rank[0], 2)
        self.assertNotEqual(chars[0]["hanja"], "校")
    def test_empty_query_returns_sample(self):
        res = router.search_hanja(q="")
        self.assertTrue(res["characters"])


class DictTest(unittest.TestCase):
    def test_dict_includes_curated_and_extended(self):
        d = router.get_dict()
        self.assertTrue(set(DB["characters"]) <= set(d["chars"]))
        self.assertIn("賟", d["chars"])
        self.assertGreater(len(d["chars"]), 25000)
        # 23만 개 한자어는 내려보내지 않음 (/lookup이 SQLite에서 찾음)
        self.assertEqual(set(d["compounds"]), set(DB["compounds"]))

    def test_dict_keeps_curated_text(self):
        d = router.get_dict()
        for k, src in DB["characters"].items():
            tup = d["chars"][k]
            self.assertEqual((tup[0], tup[1], tup[-1]), (src["hun"], src["eum"], src["meaning"]), k)
            if src.get("strokes"):
                self.assertEqual(tup[3], src["strokes"], k)
        # 0.2.8부터 한자어 뜻풀이 샘플(27개)을 빼서 다듬은 한자어는 없음 - 한자어는 확장 사전의 독음만
        self.assertEqual(d["compounds"], {})
        c = router.lookup_hanja(q="實事求是")["compounds"][0]
        self.assertEqual((c["word"], c["reading"], c["meaning"]), ("實事求是", "실사구시", ""))

    def test_dict_version_matches_manifest(self):
        manifest = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))
        self.assertEqual(router.get_dict()["version"], manifest["version"])


class RoutesTest(unittest.TestCase):
    def test_route_levels(self):
        routes = router.router.routes
        self.assertEqual(routes[("GET", "/dict")][1], 2)
        self.assertEqual(routes[("GET", "/lookup")][1], 2)
        self.assertEqual(routes[("POST", "/vocab")][1], "3a")


if __name__ == "__main__":
    unittest.main()
