"""단어장 API(/vocab) 테스트.  실행: python -m unittest discover -s tests"""

from __future__ import annotations

import asyncio
import json
import unittest

from _fake_core import load


class FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class VocabTest(unittest.TestCase):
    def setUp(self):
        # 테스트마다 새 임시 서재 폴더
        self.router = load("router")
        self.file = self.router.sdk.library_data_dir() / "vocab.json"

    def save(self, **body):
        return asyncio.run(self.router.save_vocab(FakeRequest(body)))

    def test_empty(self):
        self.assertEqual(self.router.get_vocab()["items"], [])

    def test_save_and_list(self):
        self.save(term="實事求是", reading="실사구시", meaning="사실에 입각…", paper_id="12", paper_title="실학 연구")
        items = self.router.get_vocab()["items"]
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["term"], it["reading"], it["paper_id"], it["paper_title"]), ("實事求是", "실사구시", "12", "실학 연구"))
        self.assertRegex(it["added_at"], r"^\d{4}-\d\d-\d\dT")

    def test_same_term_same_paper_is_updated_not_duplicated(self):
        self.save(term="學", reading="배울 학", paper_id="1")
        self.save(term="問", reading="물을 문", paper_id="1")
        self.save(term="學", reading="배울 학", paper_id="1")
        self.assertEqual([it["term"] for it in self.router.get_vocab()["items"]], ["學", "問"])

    def test_same_term_other_paper_is_separate(self):
        self.save(term="學", paper_id="1")
        self.save(term="學", paper_id="2")
        self.assertEqual(len(self.router.get_vocab()["items"]), 2)
        self.assertEqual(len(self.router.get_vocab(paper_id="2")["items"]), 1)

    def test_compat_ideograph_normalized(self):
        self.save(term="樂", paper_id="1")  # 호환용 樂
        self.assertEqual(self.router.get_vocab()["items"][0]["term"], "樂")
        self.router.delete_vocab(term="樂", paper_id="1")
        self.assertEqual(self.router.get_vocab()["items"], [])

    def test_delete_only_that_paper(self):
        self.save(term="學", paper_id="1")
        self.save(term="學", paper_id="2")
        res = self.router.delete_vocab(term="學", paper_id="1")
        self.assertEqual(res["removed"], 1)
        self.assertEqual([it["paper_id"] for it in self.router.get_vocab()["items"]], ["2"])

    def test_delete_missing_is_noop(self):
        self.assertEqual(self.router.delete_vocab(term="無", paper_id="9")["removed"], 0)
        self.assertFalse(self.file.exists())

    def test_empty_term_not_saved(self):
        self.save(term="  ", paper_id="1")
        self.assertEqual(self.router.get_vocab()["items"], [])

    def test_file_is_valid_json_and_no_tmp_left(self):
        self.save(term="學", paper_id="1")
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8"))[0]["term"], "學")
        self.assertFalse(self.file.with_name("vocab.json.tmp").exists())

    def test_corrupt_file_reads_as_empty(self):
        self.file.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.router.get_vocab()["items"], [])

    def test_save_when_replace_is_denied(self):
        # Google Drive 동기화·백신이 파일을 잡고 있어 바꿔치기가 계속 거부되는 경우 → 직접 써서 저장 성공
        import pathlib
        from unittest import mock

        def deny(self, target):
            raise PermissionError(32, "다른 프로세스가 파일을 사용 중")

        self.save(term="學", paper_id="1")
        with mock.patch.object(pathlib.Path, "replace", deny), mock.patch("time.sleep"):
            self.save(term="問", paper_id="1")
        self.assertEqual([it["term"] for it in self.router.get_vocab()["items"]], ["問", "學"])
        self.assertFalse(self.file.with_name("vocab.json.tmp").exists())

    def test_write_failure_reports_cause(self):
        import pathlib
        from unittest import mock

        def deny(self, *a, **k):
            raise PermissionError(13, "Access is denied")

        with mock.patch.object(pathlib.Path, "write_text", deny):
            with self.assertRaises(Exception) as ctx:
                self.save(term="學", paper_id="1")
        self.assertEqual(getattr(ctx.exception, "status_code", None), 500)
        self.assertIn("PermissionError", str(getattr(ctx.exception, "detail", "")))

    def test_sdk_returning_str_path(self):
        d = self.router.sdk.library_data_dir()
        self.router.sdk.library_data_dir = lambda create=True: str(d)
        self.save(term="學", paper_id="1")
        self.assertEqual(self.router.get_vocab()["items"][0]["term"], "學")

    def test_route_levels(self):
        routes = self.router.router.routes
        self.assertEqual(routes[("GET", "/vocab")][1], 2)
        self.assertEqual(routes[("POST", "/vocab")][1], "3a")
        self.assertEqual(routes[("DELETE", "/vocab")][1], "3a")


if __name__ == "__main__":
    unittest.main()
