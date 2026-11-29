#!/usr/bin/env python3
"""Paperdana 애드온 자체 유효성 검사 및 배포용 ZIP 패키징 스크립트.

외부 개발 환경에서 코어 앱 없이도 독립적으로 실행할 수 있습니다:
    python package.py

실행 시 현재 애드온의 규격과 무결성을 검증하고, OS 임시 파일이나
개발 전용 파일(.vscode, stubs, __pycache__ 등)을 자동으로 제외한
순수 배포본(dist/<id>-<version>.zip)을 생성합니다.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ID_RE = re.compile(r"^[a-z0-9_]{2,32}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
REQUIRED_FIELDS = ["id", "name", "version", "description", "icon", "author", "api_version"]
SVG_SAFE_TAGS = {"path", "circle", "rect", "line", "polyline", "polygon", "ellipse"}

# ZIP 패키징 시 배제할 개발 전용 및 OS 임시 파일/폴더
EXCLUDE_DIRS = {"__pycache__", ".git", ".github", ".venv", ".vscode", "stubs", "dist", ".pytest_cache", "tempimg01", "tools", "tests"}
EXCLUDE_FILES = {"package.py", ".DS_Store", "Thumbs.db", ".gitignore", ".gitattributes"}
EXCLUDE_EXTS = {".pyc", ".pyo", ".tmp", ".d.ts"}


def strip_js(src: str) -> str:
    """JS 문자열·주석을 공백으로 치환하여 괄호 수를 정확히 계산한다."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "'\"`":
            quote = c
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def validate(root: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    # 1. addon.json
    mf_path = root / "addon.json"
    if not mf_path.is_file():
        errors.append("addon.json 파일이 없습니다.")
        return errors, warnings

    try:
        manifest = json.loads(mf_path.read_text(encoding="utf-8"))
    except Exception as e:
        errors.append(f"addon.json JSON 문법 오류: {e}")
        return errors, warnings

    for req in REQUIRED_FIELDS:
        if not manifest.get(req):
            errors.append(f"addon.json 필수 필드 누락: '{req}'")

    aid = str(manifest.get("id") or "")
    if not ID_RE.match(aid):
        errors.append(f"addon.json 'id' 형식 불일치 (소문자/숫자/밑줄 2~32자): '{aid}'")

    ver = str(manifest.get("version") or "")
    if not SEMVER_RE.match(ver):
        errors.append(f"addon.json 'version' 시맨틱 버저닝(주.부.수) 형식 불일치: '{ver}'")

    if manifest.get("api_version") != 1:
        errors.append(f"addon.json 'api_version'은 1이어야 합니다 (현재: {manifest.get('api_version')})")

    # 2. 문서
    if not (root / "README.md").is_file():
        errors.append("README.md 파일이 없습니다.")
    if not (root / "CHANGELOG.md").is_file():
        errors.append("CHANGELOG.md 파일이 없습니다.")

    # 3. 아이콘 (SVG 또는 PNG/WebP 래스터 이미지)
    icon_raw = manifest.get("icon")
    if isinstance(icon_raw, dict):
        # 다크/라이트 테마별 이미지 객체
        for theme_key in ("light", "dark"):
            img_val = str(icon_raw.get(theme_key) or "")
            if img_val:
                img_path = root / "static" / img_val
                if not img_path.is_file():
                    errors.append(f"테마별 아이콘 파일이 없습니다 (icon.{theme_key}): {img_path}")
                elif not re.search(r"\.(svg|png|webp|jpg|jpeg)$", img_val, re.I):
                    errors.append(f"지원되지 않는 이미지 포맷입니다 (icon.{theme_key}): {img_val}")
    elif isinstance(icon_raw, str):
        icon_val = icon_raw.strip()
        if icon_val.lower().endswith(".svg"):
            icon_path = root / "static" / icon_val
            if not icon_path.is_file():
                errors.append(f"아이콘 파일이 없습니다: {icon_path}")
            else:
                try:
                    tree = ET.fromstring(icon_path.read_text(encoding="utf-8"))
                    vb = tree.get("viewBox", "").strip()
                    if vb != "0 0 24 24":
                        warnings.append(f"아이콘 viewBox는 '0 0 24 24' 규격을 권장합니다 (현재: '{vb}')")
                    if tree.get("fill") != "none":
                        errors.append("아이콘 root fill 속성은 'none'이어야 합니다.")
                    if tree.get("stroke") != "currentColor":
                        errors.append("아이콘 root stroke 속성은 'currentColor'이어야 합니다.")
                    for el in tree.iter():
                        tag = el.tag.split("}")[-1]
                        if tag not in SVG_SAFE_TAGS and tag != "svg":
                            errors.append(f"아이콘에 비허용된 SVG 태그가 있습니다: <{tag}>")
                except Exception as e:
                    errors.append(f"아이콘 SVG 파싱 오류: {e}")
        elif re.search(r"\.(png|webp|jpg|jpeg)$", icon_val, re.I):
            icon_path = root / "static" / icon_val
            if not icon_path.is_file():
                errors.append(f"래스터 아이콘(PNG/WebP) 파일이 없습니다: {icon_path}")
            else:
                if icon_path.stat().st_size > 256 * 1024:
                    warnings.append(f"래스터 아이콘 용량이 256KB를 초과합니다 ({icon_path.stat().st_size // 1024}KB). 최적화를 권장합니다.")

    # 4. static/main.js
    main_js = root / "static" / "main.js"
    if main_js.is_file():
        src = main_js.read_text(encoding="utf-8")
        code = strip_js(src)
        for op, cl, nm in (("{", "}", "중괄호"), ("(", ")", "괄호"), ("[", "]", "대괄호")):
            if code.count(op) != code.count(cl):
                errors.append(f"main.js {nm} 불균형 ({op}={code.count(op)}, {cl}={code.count(cl)})")
        if "Paperdana.addons.define(" in src:
            tail = code.rstrip()
            if not tail.endswith("});") and not tail.endswith("})"):
                errors.append("Paperdana.addons.define(...) 호출이 닫히지 않았습니다 (끝에 '});' 필요)")
            if not re.search(r"^\s*return\s*\{", code, re.M):
                errors.append("define 콜백이 객체를 반환하지 않습니다 (return { ... })")

    # 5. static/style.css
    style_css = root / "static" / "style.css"
    if style_css.is_file() and aid:
        css = style_css.read_text(encoding="utf-8")
        scopes = [f".addon-{aid}", f".addon-{aid.replace('_', '-')}", f".addon-{aid.split('_')[-1]}"]
        if not any(s in css for s in scopes):
            warnings.append(f"style.css에 네임스페이스 스코프 '{scopes[0]}' 접두어가 권장됩니다.")
        if "--accent-purple" in css:
            warnings.append("style.css에 '--accent-purple'이 있습니다. Paperdana 가이드에 따라 '--accent-blue'를 사용하십시오.")

    # 6. 파이썬 문법 검사
    for py in root.glob("*.py"):
        if py.name == "package.py":
            continue
        try:
            ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except SyntaxError as e:
            errors.append(f"{py.name} 파이썬 문법 오류: {e}")

    return errors, warnings


def pack(root: Path) -> Path:
    manifest = json.loads((root / "addon.json").read_text(encoding="utf-8"))
    aid = manifest["id"]
    ver = manifest["version"]
    dist_dir = root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_zip = dist_dir / f"{aid}-{ver}.zip"

    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for cur, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for f in files:
                if f in EXCLUDE_FILES or any(f.endswith(ext) for ext in EXCLUDE_EXTS):
                    continue
                file_p = Path(cur) / f
                rel_p = file_p.relative_to(root)
                zf.write(file_p, str(rel_p).replace("\\", "/"))

    return out_zip


def main() -> int:
    root = Path(__file__).resolve().parent
    print(f"=== Paperdana 애드온 검증 및 빌드: {root.name} ===")

    errors, warnings = validate(root)

    for w in warnings:
        print(f"⚠️  경고: {w}")

    if errors:
        print(f"\n❌ 빌드 실패 ({len(errors)}개 오류):")
        for e in errors:
            print(f"  - {e}")
        return 1

    print("\n✅ 모든 규격 검사를 통과했습니다!")
    out_zip = pack(root)
    size_kb = out_zip.stat().st_size / 1024
    print(f"\n📦 배포 패키지 생성 완료:")
    print(f"  - 파일: {out_zip}")
    print(f"  - 크기: {size_kb:.1f} KB")
    print(f"  - 사용법: Paperdana 앱 [추가 기능] 메뉴에서 [ZIP으로 설치]를 눌러 이 파일을 선택하십시오.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
