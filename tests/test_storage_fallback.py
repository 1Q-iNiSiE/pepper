"""코어 SDK의 서재 데이터 폴더 API가 가이드와 다를 때의 저장 대비책 테스트.

실제 코어(2026-11)에서 sdk.library_data_dir() 호출이 AttributeError를 냄 → 단어장 저장 HTTP 500.
router._library_data_dir: library_data_dir() → library_dir()/data → 없으면 설정 저장소(sdk.settings).
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from _fake_core import FakeSettings, load


class FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class NoDirSdk:
    """서재 폴더 API가 없는 SDK"""
    def __init__(self):
        self.settings = FakeSettings()


class BrokenDirSdk(NoDirSdk):
    """메서드는 있지만 내부에서 AttributeError"""
    def library_data_dir(self, create=True):
        raise AttributeError("'Sdk' object has no attribute '_library_root'")


class LibraryDirOnlySdk(NoDirSdk):
    def __init__(self):
        super().__init__()
        self.root = Path(tempfile.mkdtemp(prefix="pepper_lib_"))

    def library_dir(self, create=True):
        return str(self.root)


class BareSdk:
    """설정 저장소도 없는 SDK — 저장이 불가능하면 진단 정보를 담아 실패해야 함"""
    def router(self):
        return None


class FallbackTest(unittest.TestCase):
    def use(self, fake):
        r = load("router")
        r.sdk = fake  # router 함수들은 모듈 전역 sdk를 씀
        return r

    def save(self, r, **body):
        return asyncio.run(r.save_vocab(FakeRequest(body)))

    def test_no_dir_api_uses_settings(self):
        r = self.use(NoDirSdk())
        self.save(r, term="學", paper_id="1")
        asyncio.run(r.add_history(FakeRequest({"term": "問", "paper_id": "1"})))
        self.assertEqual([it["term"] for it in r.get_vocab()["items"]], ["學"])
        self.assertEqual([it["term"] for it in r.get_history()["items"]], ["問"])
        self.assertEqual(json.loads(r.sdk.settings.get("_store_vocab"))[0]["term"], "學")
        r.delete_vocab(term="學", paper_id="1")
        self.assertEqual(r.get_vocab()["items"], [])

    def test_broken_dir_api_uses_settings(self):
        r = self.use(BrokenDirSdk())
        self.save(r, term="學", paper_id="1")
        self.assertEqual([it["term"] for it in r.get_vocab()["items"]], ["學"])

    def test_library_dir_only(self):
        fake = LibraryDirOnlySdk()
        r = self.use(fake)
        self.save(r, term="學", paper_id="1")
        self.assertTrue((fake.root / "data" / "vocab.json").is_file())
        self.assertEqual(fake.settings.get("_store_vocab", ""), "")

    def test_migrates_settings_to_file_when_dir_appears(self):
        fake = LibraryDirOnlySdk()
        fake.settings.set("_store_vocab", json.dumps([{"term": "問", "paper_id": "1"}], ensure_ascii=False))
        r = self.use(fake)
        self.save(r, term="學", paper_id="1")
        self.assertEqual([it["term"] for it in r.get_vocab()["items"]], ["學", "問"])
        self.assertEqual(fake.settings.get("_store_vocab", ""), "")
        on_disk = json.loads((fake.root / "data" / "vocab.json").read_text(encoding="utf-8"))
        self.assertEqual([it["term"] for it in on_disk], ["學", "問"])

    def test_official_library_dir_is_preferred(self):
        # 코어 공식 API(library_dir)를 먼저 씀 → 나중에 library_data_dir 별칭이 다른 곳을 가리켜도 위치 유지
        class Both(LibraryDirOnlySdk):
            def library_data_dir(self, create=True):
                return self.root / "elsewhere"
        fake = Both()
        r = self.use(fake)
        self.save(r, term="學", paper_id="1")
        self.assertTrue((fake.root / "data" / "vocab.json").is_file())
        self.assertFalse((fake.root / "elsewhere").exists())

    def test_failure_detail_lists_sdk_attributes(self):
        r = self.use(BareSdk())
        with self.assertRaises(Exception) as ctx:
            self.save(r, term="學", paper_id="1")
        detail = str(getattr(ctx.exception, "detail", ""))
        self.assertEqual(getattr(ctx.exception, "status_code", None), 500)
        self.assertIn("AttributeError", detail)
        self.assertIn("sdk: BareSdk — router", detail)

    def test_uninstall_without_dir_api_clears_settings(self):
        hooks = load("hooks")
        fake = NoDirSdk()
        fake.settings.set("_store_vocab", "[1]")
        fake.settings.set("_store_history", "[1]")
        hooks.on_uninstall(fake, delete_library_data=True)
        self.assertEqual((fake.settings.get("_store_vocab"), fake.settings.get("_store_history")), ("", ""))


if __name__ == "__main__":
    unittest.main()
