#!/usr/bin/env python3
"""애드온 버전을 한 번에 올립니다. 버전의 원본은 addon.json입니다.

    python tools/bump_version.py 0.1.5

addon.json, static/main.js(헤더 주석·__PEPPER_VERSION), README.md(제목·버전·ZIP 이름)를
함께 고칩니다. CHANGELOG.md는 내용을 직접 써야 하므로 항목이 없으면 알려 주기만 합니다.
tests/test_consistency.py가 이 파일들의 버전이 서로 맞는지 검사합니다.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def sub_exact(path: Path, pattern: str, repl: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, repl, text, flags=re.M)
    if n != count:
        sys.exit(f"{path.name}: 패턴 {pattern!r}이(가) {n}번 일치했습니다 (기대: {count}번).")
    path.write_text(new, encoding="utf-8", newline="\n")


def main() -> int:
    if len(sys.argv) != 2 or not SEMVER_RE.match(sys.argv[1]):
        print("사용법: python tools/bump_version.py <주.부.수>  (예: 0.1.5)")
        return 2
    new = sys.argv[1]
    old = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))["version"]
    if new == old:
        print(f"이미 {new}입니다.")
        return 0

    v = re.escape(old)
    sub_exact(ROOT / "addon.json", rf'("version":\s*"){v}(")', rf"\g<1>{new}\g<2>")
    sub_exact(ROOT / "static" / "main.js", rf"(\(pepper v){v}(\))", rf"\g<1>{new}\g<2>")
    sub_exact(ROOT / "static" / "main.js", rf"(const __PEPPER_VERSION = '){v}(')", rf"\g<1>{new}\g<2>")

    print(f"{old} → {new}: addon.json, static/main.js 갱신 완료")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    minor = ".".join(new.split(".")[:2])
    if not re.search(rf"^## {re.escape(minor)}\s*$", changelog, re.M):
        print(f"⚠️  마이너 버전이 바뀌었습니다. CHANGELOG.md에 '## {minor}' 항목을 추가하세요. (패치 번호는 나열하지 않음)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
