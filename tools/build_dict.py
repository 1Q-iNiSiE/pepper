#!/usr/bin/env python3
"""확장 사전(data/hanja_ext.sqlite3)을 원본 데이터에서 다시 만듭니다.

    python tools/build_dict.py

- 직접 다듬은 원본 data/hanja_db.json은 읽기만 하고 고치지 않습니다. 런타임에서는 항상 그쪽이 우선합니다.
- 원본은 버전과 SHA-256을 고정해 내려받으므로, 누가 언제 돌려도 같은 결과가 나옵니다.
  내려받은 파일은 OS 임시 폴더(pepper_sources/)에 캐시합니다.

출처와 라이선스
- libhangul data/hanja/hanja.txt - 3-Clause BSD, Copyright (c) 2005, 2006 Choe Hwanjin
  → 확장 한자(훈·음), 한자어 독음
- Unicode Unihan Database 18.0.0 - Unicode License v3, © Unicode, Inc.
  → 모든 한자의 부수(kRSUnicode)·총획수(kTotalStrokes), 확장 한자의 영어 뜻(kDefinition),
    이체자(kTraditionalVariant·kSimplifiedVariant·kJapaneseOld/NewVariant·kSemanticVariant·kZVariant)
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
from contextlib import closing
import tempfile
import unicodedata
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURATED_PATH = ROOT / "data" / "hanja_db.json"
OUT_PATH = ROOT / "data" / "hanja_ext.sqlite3"
CACHE = Path(tempfile.gettempdir()) / "pepper_sources"

LIBHANGUL_COMMIT = "23d2cd9d10d516d523d60c562dbcc7ea08139a09"
SOURCES = {
    "hanja.txt": (
        f"https://raw.githubusercontent.com/libhangul/libhangul/{LIBHANGUL_COMMIT}/data/hanja/hanja.txt",
        "b1004034589f1357daaea3534a6136f6b5ef825afa8779886b20f0b7908bbe3b",
    ),
    "Unihan-18.0.0.zip": (
        "https://www.unicode.org/Public/18.0.0/ucd/Unihan.zip",
        "4c93ea9c1f636451729a840978f1667a53886af37ba854fdcce109721c63d43e",
    ),
}

# 프론트엔드 __PEPPER_CJK_RE와 같은 범위 (BMP 한자만)
CJK_CHAR = re.compile(r"^[㐀-䶿一-鿿]$")
CJK_WORD = re.compile(r"^[㐀-䶿一-鿿]{2,}$")


def fetch(name: str) -> Path:
    url, sha = SOURCES[name]
    path = CACHE / name
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        CACHE.mkdir(parents=True, exist_ok=True)
        print(f"내려받는 중: {url}")
        with urllib.request.urlopen(url) as r:
            data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            sys.exit(f"{name} SHA-256 불일치: {got} (기대: {sha})")
        path.write_bytes(data)
    return path


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def load_libhangul(path: Path):
    """한 글자 항목: {한자: [(음, 뜻풀이), ...]}, 단어 항목: {한자어: ([독음...], 메모)}"""
    chars: dict[str, list[tuple[str, str]]] = {}
    words: dict[str, tuple[list[str], str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) != 3:
            continue
        reading, hanja, note = parts[0].strip(), nfkc(parts[1].strip()), parts[2].strip()
        if CJK_CHAR.match(hanja):
            chars.setdefault(hanja, []).append((reading, note))
        elif CJK_WORD.match(hanja):
            readings, old_note = words.get(hanja, ([], ""))
            if reading not in readings:
                readings.append(reading)
            words[hanja] = (readings, old_note or note)
    return chars, words


def load_unihan(path: Path):
    """({한자: (부수 번호, 총획수)}, {한자: 영어 뜻})"""
    rs: dict[str, int] = {}
    strokes: dict[str, int] = {}
    definition: dict[str, str] = {}
    with zipfile.ZipFile(path) as z:
        for line in z.read("Unihan_IRGSources.txt").decode("utf-8").splitlines():
            if not line.startswith("U+"):
                continue
            cp, field, value = line.split("\t", 2)
            ch = chr(int(cp[2:], 16))
            first = value.split()[0]
            if field == "kRSUnicode":
                rs[ch] = int(re.match(r"\d+", first).group())
            elif field == "kTotalStrokes":
                strokes[ch] = int(first)
        for line in z.read("Unihan_Readings.txt").decode("utf-8").splitlines():
            if line.startswith("U+") and "\tkDefinition\t" in line:
                cp, _, value = line.split("\t", 2)
                # 'a; b; c, d' → 앞의 두 뜻만, 너무 길면 자름
                short = "; ".join(p.strip() for p in value.split(";")[:2])
                definition[chr(int(cp[2:], 16))] = short[:80]
    return {ch: (rs[ch], strokes.get(ch, 0)) for ch in rs}, definition


VARIANT_FIELDS = {
    "kTraditionalVariant": "trad",       # 간체 → 번체(정자)
    "kJapaneseOldVariant": "jold",       # 일본 신자체 → 구자체(정자)
    "kSimplifiedVariant": "simp",        # 정자 → 간체
    "kJapaneseNewVariant": "jnew",       # 정자 → 일본 신자체
    "kSemanticVariant": "other",         # 뜻이 같은 이체자
    "kZVariant": "other",                # 글꼴만 다른 이체자
}


def load_variants(path: Path) -> dict[str, dict[str, str]]:
    """{한자: {'trad': '學', 'jold': '', 'simp': '', 'jnew': '', 'other': '斈'}} - BMP 한자만, 자기 자신 제외"""
    out: dict[str, dict[str, str]] = {}
    with zipfile.ZipFile(path) as z:
        for line in z.read("Unihan_Variants.txt").decode("utf-8").splitlines():
            if not line.startswith("U+"):
                continue
            cp, field, value = line.split("\t", 2)
            col = VARIANT_FIELDS.get(field)
            if not col:
                continue
            ch = chr(int(cp[2:], 16))
            if not CJK_CHAR.match(ch):
                continue
            row = out.setdefault(ch, {"trad": "", "jold": "", "simp": "", "jnew": "", "other": ""})
            for tok in value.split():
                v = chr(int(tok.split("<")[0][2:], 16))  # 'U+6588<kLau,...' → 斈
                if v != ch and CJK_CHAR.match(v) and v not in row[col]:
                    row[col] += v
    return {ch: row for ch, row in out.items() if any(row.values())}


def _initial_medial(syllable: str):
    c = ord(syllable) - 0xAC00
    return (c // 588, (c % 588) // 28) if 0 <= c < 11172 else (None, None)


def is_dueum_of(src: str, dst: str) -> bool:
    """dst가 src의 첫 음절에 두음법칙을 적용한 형태인가 (예: 라각→나각, 녀자→여자, 력사→역사)"""
    if len(src) != len(dst) or src == dst or src[1:] != dst[1:]:
        return False
    (i1, m1), (i2, m2) = _initial_medial(src[0]), _initial_medial(dst[0])
    if m1 is None or m1 != m2:
        return False
    y_like = {2, 6, 12, 17, 20}  # ㅑ ㅕ ㅛ ㅠ ㅣ
    if i1 == 5:  # ㄹ
        return i2 == (11 if m1 in y_like else 2)  # → ㅇ / ㄴ
    if i1 == 2:  # ㄴ
        return i2 == 11 and m1 in y_like  # → ㅇ
    return False


def resolve_readings(readings: list[str]) -> list[str]:
    """libhangul은 입력기용이라 두음법칙 적용 전 형태도 함께 등재함 → 적용 전 형태를 지움.
    그 밖의 복수 독음(예: 가곽/가확)은 어느 쪽이 맞는지 기계적으로 가릴 수 없어 모두 남김."""
    return [r for r in readings if not any(is_dueum_of(r, o) for o in readings)] or readings


def first_hun(note: str, reading: str) -> str:
    """'다닐 행, 행할 행' → '다닐'"""
    head = note.split(",")[0].strip()
    if head.endswith(" " + reading):
        head = head[: -len(reading) - 1].strip()
    return head


CURATED_RADICAL_LABELS: dict[str, str] = {}


def radical_label(num: int, lib_chars) -> str:
    """부수 번호 → '宀 (집 면)'. 다듬은 사전에 쓰인 표기가 있으면 그대로 따르고, 없으면 libhangul 훈·음."""
    rad = nfkc(chr(0x2F00 + num - 1))
    if rad in CURATED_RADICAL_LABELS:
        return CURATED_RADICAL_LABELS[rad]
    entries = lib_chars.get(rad) or []
    for reading, note in entries:
        name = note.split(",")[0].strip()
        if name:
            return f"{rad} ({name})"
    return rad


def build_char_row(ch, entries, unihan, lib_chars, definition):
    readings = list(dict.fromkeys(r for r, _ in entries))
    notes = [n for _, n in entries if n]
    hun = next((first_hun(n, r) for r, n in entries if n), "")
    eum = readings[0] + (f"({','.join(readings[1:])})" if len(readings) > 1 else "")
    meaning = "; ".join(notes) or (f"(영) {definition[ch]}" if ch in definition else "")
    rad_num, strokes = unihan.get(ch, (0, 0))
    radical = radical_label(rad_num, lib_chars) if rad_num else ""
    return (ch, hun, eum, meaning, radical, strokes)


def main() -> int:
    curated = json.loads(CURATED_PATH.read_text(encoding="utf-8"))
    cur_chars, cur_comps = curated["characters"], curated["compounds"]
    lib_chars, lib_words = load_libhangul(fetch("hanja.txt"))
    unihan, definition = load_unihan(fetch("Unihan-18.0.0.zip"))

    # 다듬은 사전의 부수 표기: 부수 글자별로 가장 많이 쓰인 표기
    label_counts: dict[str, Counter] = {}
    for v in cur_chars.values():
        label = v.get("radical") or ""
        if "(" in label:  # '貝'처럼 이름 없는 표기는 제외 → libhangul 이름으로 대체
            label_counts.setdefault(label.split(" ")[0], Counter())[label] += 1
    CURATED_RADICAL_LABELS.update({rad: c.most_common(1)[0][0] for rad, c in label_counts.items()})

    char_rows = []
    # 1) 다듬은 사전에 없는 글자: libhangul 음(+영어 뜻) + Unihan 부수·획수
    for ch, entries in lib_chars.items():
        if ch not in cur_chars:
            char_rows.append(build_char_row(ch, entries, unihan, lib_chars, definition))
    # 2) 다듬은 사전의 글자 중 부수가 비었거나('', '-') 이름 없이 글자만 있는 것('人'), 획수가 빈 것:
    #    Unihan으로 채울 값만 기록. 런타임(router._char_entries)이 이 값으로 빈 곳만 메움
    fill_rows = []
    for ch, v in cur_chars.items():
        if ch not in unihan:
            continue
        rad_num, strokes = unihan[ch]
        need_rad = "(" not in (v.get("radical") or "")
        need_strokes = not v.get("strokes")
        if need_rad or need_strokes:
            label = radical_label(rad_num, lib_chars) if need_rad else ""
            fill_rows.append((ch, label if "(" in label else "", strokes if need_strokes else 0))

    comp_rows = [(w, "/".join(resolve_readings(rs)), note) for w, (rs, note) in lib_words.items() if w not in cur_comps]

    # 이체자: 그 글자나 이체자 중 하나라도 사전(다듬은 + 확장)에 있는 것만
    known_chars = set(cur_chars) | set(lib_chars)
    variants = load_variants(fetch("Unihan-18.0.0.zip"))
    var_rows = [(ch, r["trad"], r["jold"], r["simp"], r["jnew"], r["other"]) for ch, r in variants.items()
                if ch in known_chars or any(c in known_chars for c in "".join(r.values()))]

    # Google Drive 등 동기화 폴더에서 잠금 충돌을 피하려고 임시 폴더에서 만든 뒤 복사
    tmp = Path(tempfile.mkdtemp(prefix="pepper_build_")) / OUT_PATH.name
    with closing(sqlite3.connect(tmp)) as db, db:
        db.executescript("""
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
            CREATE TABLE chars (hanja TEXT PRIMARY KEY, hun TEXT, eum TEXT, meaning TEXT,
                                radical TEXT, strokes INTEGER) WITHOUT ROWID;
            CREATE TABLE curated_fill (hanja TEXT PRIMARY KEY, radical TEXT, strokes INTEGER) WITHOUT ROWID;
            CREATE TABLE compounds (word TEXT PRIMARY KEY, reading TEXT, note TEXT) WITHOUT ROWID;
            CREATE TABLE variants (hanja TEXT PRIMARY KEY, trad TEXT, jold TEXT, simp TEXT, jnew TEXT,
                                   other TEXT) WITHOUT ROWID;
        """)
        db.executemany("INSERT INTO meta VALUES (?, ?)", [
            ("libhangul_commit", LIBHANGUL_COMMIT),
            ("unihan_version", "18.0.0"),
            ("license", "libhangul hanja.txt: 3-Clause BSD, (c) 2005, 2006 Choe Hwanjin. "
                        "Unihan: Unicode License v3, (c) Unicode, Inc."),
        ])
        db.executemany("INSERT INTO chars VALUES (?, ?, ?, ?, ?, ?)", sorted(char_rows))
        db.executemany("INSERT INTO curated_fill VALUES (?, ?, ?)", sorted(fill_rows))
        db.executemany("INSERT INTO compounds VALUES (?, ?, ?)", sorted(comp_rows))
        db.executemany("INSERT INTO variants VALUES (?, ?, ?, ?, ?, ?)", sorted(var_rows))
    with closing(sqlite3.connect(tmp)) as db:
        db.execute("VACUUM")
    shutil.copyfile(tmp, OUT_PATH)
    shutil.rmtree(tmp.parent, ignore_errors=True)

    print(f"확장 한자 {len(char_rows):,}자, 부수·획수 보충 {len(fill_rows):,}자, 한자어 {len(comp_rows):,}개, "
          f"이체자 {len(var_rows):,}자")
    print(f"→ {OUT_PATH.relative_to(ROOT)} ({OUT_PATH.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
