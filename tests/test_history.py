"""최근 조회 기록 API(/history) 테스트.  실행: python -m unittest discover -s tests"""

from __future__ import annotations

import asyncio
import unittest

from _fake_core import load


class FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.router = load("router")

    def add(self, **body):
        return asyncio.run(self.router.add_history(FakeRequest(body)))

    def terms(self, **kw):
        return [it["term"] for it in self.router.get_history(**kw)["items"]]

    def test_records_most_recent_first(self):
        self.add(term="學", paper_id="1")
        self.add(term="問", paper_id="1")
        self.assertEqual(self.terms(), ["問", "學"])

    def test_repeat_moves_to_top_and_counts(self):
        self.add(term="學", paper_id="1")
        self.add(term="問", paper_id="1")
        res = self.add(term="學", paper_id="1", reading="배울 학")
        self.assertEqual(res["count"], 2)
        items = self.router.get_history()["items"]
        self.assertEqual([it["term"] for it in items], ["學", "問"])
        self.assertEqual(items[0]["count"], 2)
        self.assertLessEqual(items[0]["first_at"], items[0]["last_at"])

    def test_per_paper(self):
        self.add(term="學", paper_id="1")
        self.add(term="學", paper_id="2")
        self.assertEqual(len(self.terms()), 2)
        self.assertEqual(self.terms(paper_id="2"), ["學"])

    def test_limit(self):
        for i in range(self.router.HISTORY_LIMIT + 5):
            self.add(term=chr(0x4E00 + i), paper_id="1")
        items = self.router.get_history()["items"]
        self.assertEqual(len(items), self.router.HISTORY_LIMIT)
        self.assertEqual(items[0]["term"], chr(0x4E00 + self.router.HISTORY_LIMIT + 4))

    def test_empty_term_ignored(self):
        self.assertFalse(self.add(term=" ")["recorded"])
        self.assertEqual(self.terms(), [])

    def test_clear_one_paper(self):
        self.add(term="學", paper_id="1")
        self.add(term="問", paper_id="2")
        res = self.router.clear_history(paper_id="1")
        self.assertEqual(res["removed"], 1)
        self.assertEqual(self.terms(), ["問"])

    def test_clear_all(self):
        self.add(term="學", paper_id="1")
        self.add(term="問", paper_id="2")
        self.assertEqual(self.router.clear_history()["removed"], 2)
        self.assertEqual(self.terms(), [])

    def test_route_levels(self):
        routes = self.router.router.routes
        self.assertEqual(routes[("GET", "/history")][1], 2)
        self.assertEqual(routes[("POST", "/history")][1], "3a")
        self.assertEqual(routes[("DELETE", "/history")][1], "3a")


class HooksTest(unittest.TestCase):
    def test_uninstall_removes_vocab_and_history(self):
        hooks = load("hooks")
        from _fake_core import FakeSdk
        sdk = FakeSdk("pepper")
        for name in ("vocab.json", "history.json", "other.json"):
            (sdk.library_data_dir() / name).write_text("[]", encoding="utf-8")
        hooks.on_uninstall(sdk, delete_library_data=True)
        left = sorted(p.name for p in sdk.library_data_dir().iterdir())
        self.assertEqual(left, ["other.json"])

    def test_install_defaults(self):
        hooks = load("hooks")
        from _fake_core import FakeSdk
        sdk = FakeSdk("pepper")
        hooks.on_install(sdk)
        self.assertEqual(sdk.settings.get("record_history"), "true")
        self.assertEqual(sdk.settings.get("auto_save_vocab"), "")


if __name__ == "__main__":
    unittest.main()
