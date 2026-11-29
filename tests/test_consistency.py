"""여러 파일에 흩어진 버전·데이터가 서로 맞는지 검사합니다.  실행: python -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import json
import re
import unittest

from _fake_core import ROOT

MANIFEST = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))
VERSION = MANIFEST["version"]
MAIN_JS = (ROOT / "static" / "main.js").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")
CHANGELOG = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
DB = json.loads((ROOT / "data" / "hanja_db.json").read_text(encoding="utf-8"))


class VersionTest(unittest.TestCase):
    """버전을 올릴 때는 tools/bump_version.py를 쓰세요."""

    def test_main_js_header(self):
        self.assertIn(f"(pepper v{VERSION})", MAIN_JS)

    def test_main_js_constant(self):
        m = re.search(r"const __PEPPER_VERSION = '([^']+)'", MAIN_JS)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), VERSION)

    def test_readme_sections(self):
        # README는 제목 없이 고정 5개 섹션으로만 구성한다
        heads = re.findall(r"^## (.+)$", README, re.M)
        self.assertEqual(heads, ["하는 일", "쓰는 법", "밖으로 보내는 것", "서재 파일을 바꾸는지", "비용 · 계정"])
        self.assertTrue(README.startswith("## 하는 일"))

    def test_changelog_top_entry(self):
        # CHANGELOG는 제목 없이 '## 주.부.수' 항목으로만 묶고, 맨 위가 현재 버전과 같은 마이너여야 한다
        self.assertTrue(CHANGELOG.startswith("## "))
        m = re.search(r"^## (\d+\.\d+)(?:\.\d+)?\s*$", CHANGELOG, re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), ".".join(VERSION.split(".")[:2]), "CHANGELOG.md 맨 위 항목이 현재 마이너 버전이어야 합니다.")

    def test_no_stray_versioned_urls(self):
        # ?v=0.1.0 처럼 하드코딩된 캐시 버스팅 값이 남아 있으면 안 됨 (__PEPPER_VERSION을 쓸 것)
        for name in ("main.js", "style.css"):
            text = (ROOT / "static" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\?v=\d+\.\d+\.\d+", name)


class DataSourceTest(unittest.TestCase):
    def test_dictionary_not_embedded_in_main_js(self):
        # 사전 원본은 data/hanja_db.json 하나. main.js는 /dict로 받아 씀
        self.assertNotRegex(MAIN_JS, r"const __PEPPER_CHARS = \{")
        self.assertLess(len(MAIN_JS.encode("utf-8")), 150 * 1024)


class PackagingTest(unittest.TestCase):
    def test_dev_folders_excluded_from_zip(self):
        spec = importlib.util.spec_from_file_location("pepper_package", ROOT / "package.py")
        pkg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pkg)
        for d in ("tools", "tests", "tempimg01", ".github"):
            self.assertIn(d, pkg.EXCLUDE_DIRS)
        for f in (".gitignore", ".gitattributes"):
            self.assertIn(f, pkg.EXCLUDE_FILES)


if __name__ == "__main__":
    unittest.main()
