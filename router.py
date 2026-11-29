"""
Paperdana 페퍼: 簡易字典 애드온 백엔드 라우터.
/api/addons/pepper/... 및 /api/x/pepper/... 경로로 자동 마운트됩니다.

지원 기능:
1. GET /lookup?q=<텍스트>:
   - 직접 다듬은 원본 사전(data/hanja_db.json)을 우선 조회하고, 없는 한자·한자어는
     확장 사전(data/hanja_ext.sqlite3: libhangul 한자 2만 자·한자어 23만 개, Unihan 부수·획수)에서 찾습니다.
   - 한자어는 선택 영역을 왼쪽부터 가장 긴 단어로 끊어 읽어 찾습니다 (예: 以實事求是爲 → 實事求是).
   - HWP/LaTeX PDF 등에서 흔히 발생하는 한자 호환용 자모(CJK Compatibility Ideographs, U+F900~U+FAFF)를
     NFKC 정규화로 표준 통합 한자(U+4E00~U+9FFF)로 자동 변환하여 조회 누락을 방지합니다.
   - 동시에 네이버 한자사전 웹 쿼리 URL (https://hanja.dict.naver.com/#/search?query=...)을 반환합니다.
2. GET /search?q=<검색어>:
   - 한자, 음(한글 독음), 훈(뜻)으로 내장 한자 사전을 통합 검색합니다.
3. GET /dict:
   - 프론트엔드(static/main.js)가 시작 시 한 번 받아 메모리에 두는 압축 사전입니다.
     사전 원본은 data/hanja_db.json 하나뿐이며, 이 응답은 그로부터 만들어집니다.
     chars: {한자: [훈, 음, 뜻] 또는 [훈, 음, 부수, 획수, 뜻]}, compounds: {한자어: [독음, 뜻]}
5. GET /history, POST /history, DELETE /history:
   - PDF에서 드래그해 찾은 한자를 <서재>/addons/pepper/data/history.json에 최근 순으로 기록합니다 (최대 300개).
4. GET /vocab, POST /vocab, DELETE /vocab:
   - 서재 데이터 폴더(<서재>/addons/pepper/data/vocab.json)에 논문별 漢字 수첩(UI 이름, 내부 이름 vocab)을 영속 저장합니다.
     항목: {term, reading, meaning, paper_id, paper_title, added_at}. term + paper_id가 같으면 같은 항목.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List
from urllib.parse import quote

from fastapi import HTTPException, Request
from backend.addons.sdk import Sdk

sdk = Sdk("pepper")
router = sdk.router()

ADDON_ROOT = Path(__file__).resolve().parent
HANJA_JSON_PATH = ADDON_ROOT / "data" / "hanja_db.json"
HANJA_EXT_PATH = ADDON_ROOT / "data" / "hanja_ext.sqlite3"
CJK_RE = re.compile(r"[⺀-⿕㐀-䶿一-鿿豈-﫿]")
MAX_WORD_LEN = 13  # libhangul 최장 한자어 길이
MAX_COMPOUNDS = 6
# libhangul의 '지명' 항목 중 행정구역으로 끝나는 것만 '지명' 꼬리표를 붙임.
# 2자 '지명'에는 中央·上面·亭子처럼 흔한 일반어가 섞여 있어 꼬리표가 오해를 부름.
ADMIN_SUFFIXES = set("洞面邑郡市區里道路")


def _ext_compound_dict(row: sqlite3.Row) -> Dict[str, Any]:
    """확장 사전 한자어. libhangul 메모는 '지명' 외에는 표시하지 않음
    (예: 朝鮮의 메모 '조선민주주의인민공화국'은 한국학 문맥에서 오해를 부름)."""
    word, note = row["word"], row["note"] or ""
    admin_place = note == "지명" and len(word) >= 3 and word[-1] in ADMIN_SUFFIXES  # 一山洞, 佳景洞
    return {
        "word": word,
        "reading": row["reading"],
        "meaning": "",
        "category": "지명" if admin_place else "",
        # 행정구역형이 아닌 '지명'(中央·上面 등 일반어와 겹치는 것)은 끊어 읽을 때 일반어보다 뒤로
        "_weak": note == "지명" and not admin_place,
    }


def _public(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in entry.items() if not k.startswith("_")}

_CACHED_DB: Dict[str, Any] | None = None
_CACHED_COMPACT: Dict[str, Any] | None = None


def _normalize_cjk(text: str) -> str:
    """호환용 한자(U+F900~U+FAFF) 및 강희자전 부수(U+2F00~U+2FD5)를 표준 한자로 정규화합니다."""
    return unicodedata.normalize("NFKC", text or "")


def _load_json_db() -> Dict[str, Any]:
    """직접 다듬은 원본 사전. 확장 사전보다 항상 우선합니다."""
    global _CACHED_DB
    if _CACHED_DB is not None:
        return _CACHED_DB
    if not HANJA_JSON_PATH.is_file():
        return {"characters": {}, "compounds": {}}
    try:
        _CACHED_DB = json.loads(HANJA_JSON_PATH.read_text(encoding="utf-8"))
        return _CACHED_DB
    except Exception:
        return {"characters": {}, "compounds": {}}


def _ext_query(sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
    """확장 사전(tools/build_dict.py가 생성)을 읽기 전용으로 조회합니다. 파일이 없으면 빈 결과."""
    if not HANJA_EXT_PATH.is_file():
        return []
    try:
        conn = sqlite3.connect(HANJA_EXT_PATH.as_uri() + "?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()
    except Exception:
        return []


def _ext_in(sql_prefix: str, keys: List[str]) -> List[sqlite3.Row]:
    """WHERE key IN (...) 조회. SQLite 변수 개수 제한을 피해 나눠서 묻습니다."""
    rows: List[sqlite3.Row] = []
    for i in range(0, len(keys), 500):
        chunk = keys[i:i + 500]
        rows += _ext_query(f"{sql_prefix} IN ({','.join('?' * len(chunk))})", chunk)
    return rows


def _ext_char_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "hanja": row["hanja"], "hun": row["hun"], "eum": row["eum"], "radical": row["radical"],
        "strokes": row["strokes"], "level": "확장", "meaning": row["meaning"], "examples": [],
    }


def _char_entries(chars: List[str]) -> Dict[str, Dict[str, Any]]:
    """다듬은 사전 → (빈 부수·획수는 Unihan 보충) → 없으면 확장 사전."""
    curated = _load_json_db().get("characters", {})
    out: Dict[str, Dict[str, Any]] = {}
    fills = {r["hanja"]: r for r in _ext_in("SELECT hanja, radical, strokes FROM curated_fill WHERE hanja",
                                            [c for c in chars if c in curated])}
    for ch in chars:
        if ch in curated:
            entry = dict(curated[ch])
            fill = fills.get(ch)
            if fill is not None:
                # 빈 부수('', '-')나 이름 없는 부수('人')만 '人 (사람 인)' 형식으로 보충
                if fill["radical"] and "(" not in (entry.get("radical") or ""):
                    entry["radical"] = fill["radical"]
                entry["strokes"] = entry.get("strokes") or fill["strokes"]
            out[ch] = entry
    for row in _ext_in("SELECT * FROM chars WHERE hanja", [c for c in chars if c not in out]):
        out[row["hanja"]] = _ext_char_dict(row)
    return out


def _cjk_runs(text: str) -> List[str]:
    """'以實事求是爲 學問' → ['以實事求是爲', '學問']"""
    runs, cur = [], ""
    for ch in _normalize_cjk(text):
        if CJK_RE.match(ch):
            cur += ch
        elif cur:
            runs.append(cur)
            cur = ""
    if cur:
        runs.append(cur)
    return runs


def _find_compounds(text: str) -> List[Dict[str, Any]]:
    """선택 영역을 왼쪽부터 가장 긴 한자어로 끊어 읽습니다 (최장 일치).
    예: '以實事求是爲學' → [實事求是]. 다듬은 사전의 뜻풀이 항목이 확장 사전보다 우선합니다.
    행정구역형이 아닌 '지명'(中央·上面 등)은 같은 위치에 다른 단어가 있으면 그 단어에 양보하고,
    그 위치에 다른 단어가 없거나 드래그한 한자 묶음 전체와 정확히 같을 때만 씁니다."""
    runs = _cjk_runs(text)
    candidates = sorted({run[i:i + n] for run in runs for n in range(2, min(MAX_WORD_LEN, len(run)) + 1)
                         for i in range(len(run) - n + 1)})
    if not candidates:
        return []
    curated = _load_json_db().get("compounds", {})
    known: Dict[str, Dict[str, Any]] = {}
    for row in _ext_in("SELECT word, reading, note FROM compounds WHERE word", [w for w in candidates if w not in curated]):
        known[row["word"]] = _ext_compound_dict(row)
    for w in candidates:
        if w in curated:
            known[w] = curated[w]

    found: List[Dict[str, Any]] = []
    for run in runs:
        i = 0
        while i < len(run):
            words = [run[i:i + n] for n in range(min(MAX_WORD_LEN, len(run) - i), 1, -1) if run[i:i + n] in known]
            if not words:
                i += 1
                continue
            general = [w for w in words if not known[w].get("_weak")]
            if words[0] == run:  # 묶음 전체와 정확히 같으면 지명이라도 그대로
                pick = words[0]
            else:
                pick = general[0] if general else words[0]
            if known[pick] not in found:
                found.append(known[pick])
            i += len(pick)
    return [_public(c) for c in found[:MAX_COMPOUNDS]]


# ── 이체자 (Unihan) ──────────────────────────────────────────────────────
# variants 표: trad(간체→번체), jold(신자체→구자체), simp(정자→간체), jnew(정자→신자체), other(의미·글꼴 이체)
VARIANT_KINDS = (("trad", "정자"), ("jold", "정자"), ("simp", "간체"), ("jnew", "신자체"), ("other", "이체"))


def _variant_rows(chars: List[str]) -> Dict[str, sqlite3.Row]:
    return {r["hanja"]: r for r in _ext_in("SELECT * FROM variants WHERE hanja", list(chars))}


def _variant_list(row: sqlite3.Row | None) -> List[Dict[str, str]]:
    """[{char: '学', kind: '간체·신자체'}, {char: '斈', kind: '이체'}] - 같은 글자는 종류를 합침"""
    if row is None:
        return []
    kinds: Dict[str, List[str]] = {}
    for col, label in VARIANT_KINDS:
        for c in row[col] or "":
            if label not in kinds.setdefault(c, []):
                kinds[c].append(label)
    return [{"char": c, "kind": "·".join(ks)} for c, ks in kinds.items()]


def _orthodox(row: sqlite3.Row | None) -> List[tuple]:
    """간체·신자체 → [(정자, '간체'|'신자체'|'간체·신자체')]"""
    if row is None:
        return []
    out: Dict[str, List[str]] = {}
    for col, label in (("trad", "간체"), ("jold", "신자체")):
        for c in row[col] or "":
            out.setdefault(c, []).append(label)
    return [(c, "·".join(ls)) for c, ls in out.items()]


def _resolve_chars(chars: List[str]) -> tuple:
    """글자별 사전 항목 + 이체자. 훈이 없는 글자(간체·신자체 등)는 훈이 있는 정자 항목으로 대신 보여 주고
    'via'에 원래 종류를 적음. 반환: (항목 dict, 정자로 바꾼 글자 dict)"""
    vrows = _variant_rows(chars)
    orth_chars = [o for ch in chars for o, _ in _orthodox(vrows.get(ch))]
    entries = _char_entries(list(dict.fromkeys(list(chars) + orth_chars)))
    out: Dict[str, Dict[str, Any]] = {}
    swapped: Dict[str, str] = {}
    for ch in chars:
        entry = entries.get(ch)
        if not (entry and entry.get("hun")):
            for o, kind in _orthodox(vrows.get(ch)):
                if entries.get(o) and entries[o].get("hun"):
                    own = entry or {}
                    entry = {**entries[o], "hanja": ch, "via": {"char": o, "kind": kind}}
                    # 풀이는 정자에서 빌리되 부수·획수는 그 글자 자신의 값 (实: 宀 8획, 實: 宀 14획)
                    if own.get("radical") or own.get("strokes"):
                        entry["radical"], entry["strokes"] = own.get("radical", ""), own.get("strokes", 0)
                    swapped[ch] = o
                    break
        if entry is not None:
            entry = dict(entry)
            entry["variants"] = _variant_list(vrows.get(ch))
            out[ch] = entry
    return out, swapped


def _addon_version() -> str:
    try:
        return str(json.loads((ADDON_ROOT / "addon.json").read_text(encoding="utf-8")).get("version") or "")
    except Exception:
        return ""


def _compact_char(entry: Dict[str, Any]) -> List[Any]:
    """main.js의 __pepperLocalLookup이 읽는 튜플 형식으로 변환합니다."""
    hun, eum, meaning = entry.get("hun", ""), entry.get("eum", ""), entry.get("meaning", "")
    radical, strokes = entry.get("radical") or "", entry.get("strokes") or 0
    if radical or strokes:
        return [hun, eum, radical, strokes, meaning]
    return [hun, eum, meaning]


def build_compact_dict() -> Dict[str, Any]:
    """프론트엔드용 압축 사전: 한자는 전부(다듬은 사전 + 확장), 한자어는 다듬은 것만.
    23만 개 한자어는 크기 때문에 내려보내지 않고 /lookup이 SQLite에서 찾습니다."""
    global _CACHED_COMPACT
    if _CACHED_COMPACT is not None:
        return _CACHED_COMPACT
    db = _load_json_db()
    curated_chars = db.get("characters", {})
    chars = {k: _compact_char(v) for k, v in _char_entries(list(curated_chars)).items()}
    for row in _ext_query("SELECT * FROM chars"):
        chars.setdefault(row["hanja"], _compact_char(_ext_char_dict(row)))
    _CACHED_COMPACT = {
        "version": _addon_version(),
        "chars": chars,
        # 이체자: {한자: [trad, jold, simp, jnew, other]} - main.js가 정자 대체·이체자 줄에 씀
        "variants": {r["hanja"]: [r["trad"], r["jold"], r["simp"], r["jnew"], r["other"]]
                     for r in _ext_query("SELECT * FROM variants")},
        "compounds": {
            k: [v.get("reading", ""), v.get("meaning", "")] for k, v in db.get("compounds", {}).items()
        },
    }
    return _CACHED_COMPACT


@router.get("/dict", level=2)
def get_dict():
    """프론트엔드 내장 조회용 압축 사전."""
    return build_compact_dict()


def _compounds_with_orthodox(text: str, swapped: Dict[str, str]) -> List[Dict[str, Any]]:
    """원문 그대로 찾은 한자어 + 간체·신자체를 정자로 바꿔 찾은 한자어 (예: 实事求是 → 實事求是)"""
    found = _find_compounds(text)
    if swapped:
        seen = {c["word"] for c in found}
        normalized = "".join(swapped.get(ch, ch) for ch in text)
        for c in _find_compounds(normalized):
            if c["word"] not in seen:
                found.append(c)
                seen.add(c["word"])
    return found[:MAX_COMPOUNDS]


@router.get("/lookup", level=2)
def lookup_hanja(q: str = ""):
    """드래그하거나 선택한 텍스트에서 한자 및 한자어를 분석하여 반환합니다."""
    raw_q = q.strip()
    clean_q = _normalize_cjk(raw_q)

    cjk_chars: List[str] = []
    for ch in clean_q:
        if CJK_RE.match(ch) and ch not in cjk_chars:
            cjk_chars.append(ch)

    entries, swapped = _resolve_chars(cjk_chars)
    characters = [entries.get(ch) or {
        "hanja": ch,
        "hun": "사전 확장 조회",
        "eum": "-",
        "radical": "-",
        "strokes": 0,
        "level": "확장자",
        "meaning": "네이버 한자사전 링크에서 상세 고전 자전 풀이를 확인할 수 있습니다.",
        "examples": [],
    } for ch in cjk_chars]

    cjk_joined = "".join(cjk_chars)
    naver_query = cjk_joined if cjk_joined else clean_q
    return {
        "status": "ok",
        "query": raw_q,
        "cjk_count": len(cjk_chars),
        "compounds": _compounds_with_orthodox(clean_q, swapped),
        "characters": characters,
        "naver_url": f"https://hanja.dict.naver.com/#/search?query={quote(naver_query)}",
    }


def _eum_tokens(eum: str) -> List[str]:
    """'감(함)', '락,악,요' 같은 음 표기를 개별 음 목록으로 나눈다."""
    return eum.replace("(", " ").replace(")", " ").replace(",", " ").split()


def _char_rank(v: Dict[str, Any], kw: str) -> int:
    """한자 검색 결과의 관련도(작을수록 위). 음 일치 > 훈 일치 > 뜻풀이 포함."""
    if v.get("hanja") == kw:
        return 0
    toks = _eum_tokens(v.get("eum", ""))
    if toks and toks[0] == kw:
        return 1
    if kw in toks:
        return 2
    hun = v.get("hun", "")
    if hun == kw or hun.split()[:1] == [kw]:
        return 3
    if kw in hun:
        return 4
    return 5


def _compound_rank(v: Dict[str, Any], kw: str) -> int:
    """한자어 검색 결과의 관련도. 독음·표제어 일치 > 포함 > 뜻풀이 포함."""
    reading = v.get("reading", "")
    if v.get("word") == kw or kw in reading.split("/"):
        return 0
    if kw in v.get("word", ""):
        return 1
    if kw in reading:
        return 2
    return 3

@router.get("/search", level=2)
def search_hanja(q: str = ""):
    """한자, 음(독음), 훈(뜻)으로 내장 한자 사전을 통합 검색합니다."""
    keyword = _normalize_cjk(q.strip())
    db = _load_json_db()
    char_map = db.get("characters", {})
    compound_map = db.get("compounds", {})

    if not keyword:
        return {
            "status": "ok",
            "query": "",
            "compounds": list(compound_map.values())[:6],
            "characters": list(char_map.values())[:12],
        }

    compounds = [
        v for v in compound_map.values()
        if keyword in v.get("word", "")
        or keyword in v.get("reading", "")
        or keyword in v.get("meaning", "")
    ]
    characters = [
        v for v in char_map.values()
        if keyword in v.get("hanja", "")
        or keyword == v.get("eum", "")
        or keyword in _eum_tokens(v.get("eum", ""))
        or keyword in v.get("hun", "")
        or keyword in v.get("meaning", "")
    ]

    # 확장 사전: 한자어는 독음이 정확히 같거나(복수 독음 중 하나 포함) 한자를 포함하는 것, 한자는 음이 같은 것
    seen_words = {c.get("word") for c in compounds}
    for row in _ext_query(
        "SELECT word, reading, note FROM compounds WHERE reading = ?1 OR reading LIKE ?1 || '/%' "
        "OR reading LIKE '%/' || ?1 OR word = ?1 OR (length(?1) >= 2 AND word LIKE '%' || ?1 || '%') LIMIT 30",
        [keyword],
    ):
        if row["word"] not in seen_words:
            compounds.append(_public(_ext_compound_dict(row)))
    seen_chars = {c.get("hanja") for c in characters}
    for row in _ext_query(
        "SELECT * FROM chars WHERE hanja = ?1 OR eum = ?1 OR eum LIKE ?1 || '(%' "
        "OR eum LIKE '%(' || ?1 || ',%' OR eum LIKE '%,' || ?1 || ',%' OR eum LIKE '%,' || ?1 || ')' "
        "OR eum LIKE '%(' || ?1 || ')' LIMIT 40",
        [keyword],
    ):
        if row["hanja"] not in seen_chars:
            characters.append(_ext_char_dict(row))

    # 관련도 순 정렬(안정 정렬): 음·독음이 정확히 같은 것이 먼저, 뜻풀이에 우연히 들어간 것은 맨 뒤
    compounds.sort(key=lambda v: _compound_rank(v, keyword))
    characters.sort(key=lambda v: _char_rank(v, keyword))
    return {
        "status": "ok",
        "query": keyword,
        "compounds": compounds[:10],
        "characters": characters[:20],
        "naver_url": f"https://hanja.dict.naver.com/#/search?query={quote(keyword)}",
    }


def _read_json_list(f: Path) -> List[Dict[str, Any]]:
    """서재 데이터 JSON 목록 읽기. 없거나 깨졌으면 빈 목록."""
    if not f.is_file():
        return []
    try:
        items = json.loads(f.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _library_data_dir(create: bool = True) -> Path | None:
    """서재 데이터 폴더(<서재>/addons/<id>/data/). 코어 SDK에 따라 없을 수 있어 None을 돌려줄 수 있음.
    - 코어 공식 API는 sdk.library_dir(create=True) → <서재>/addons/<id>/ (코어 팀 확인, 2026-11).
      가이드 §4의 sdk.library_data_dir()는 문서 오기였고 나중에 별칭으로 추가될 예정 → 공식 메서드를 먼저 써서
      별칭이 생겨도 저장 위치가 바뀌지 않게 함
    - 둘 다 안 되면 None → 설정 저장소에 보관 (_load_list/_save_list)
    - SDK가 문자열 경로를 돌려줘도 되게 Path로 감쌈"""
    for getter in (lambda: Path(sdk.library_dir()) / "data", lambda: sdk.library_data_dir()):
        try:
            d = Path(getter())
        except Exception:  # noqa: BLE001 - 메서드가 없거나 내부에서 실패
            continue
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d
    return None


def _settings_key(name: str) -> str:
    return f"_store_{name}"


def _load_list(name: str) -> List[Dict[str, Any]]:
    """단어장('vocab')·조회 기록('history') 목록 읽기. 서재 데이터 폴더가 있으면 그 파일,
    없으면 애드온 설정 저장소. 설정 저장소에 남아 있던 것은 폴더가 생기면 파일로 옮김."""
    d = _library_data_dir()
    stored: List[Dict[str, Any]] = []
    try:
        raw = sdk.settings.get(_settings_key(name), "")
        stored = json.loads(raw) if raw else []
        stored = stored if isinstance(stored, list) else []
    except Exception:  # noqa: BLE001
        stored = []
    if d is None:
        return stored
    f = d / f"{name}.json"
    items = _read_json_list(f)
    if stored:  # 설정 저장소 → 파일로 옮김 (파일 쪽을 우선, 겹치지 않는 것만 뒤에 붙임)
        seen = {(it.get("term"), str(it.get("paper_id", ""))) for it in items}
        items += [it for it in stored if (it.get("term"), str(it.get("paper_id", ""))) not in seen]
        _write_json_list(f, items)
        sdk.settings.set(_settings_key(name), "")
    return items


def _save_list(name: str, items: List[Dict[str, Any]]) -> None:
    d = _library_data_dir()
    if d is None:
        sdk.settings.set(_settings_key(name), json.dumps(items, ensure_ascii=False))
    else:
        _write_json_list(d / f"{name}.json", items)


def _write_json_list(f: Path, items: List[Dict[str, Any]]) -> None:
    """임시 파일에 쓴 뒤 바꿔치기 - 저장 도중 앱이 꺼져도 파일이 깨지지 않음.
    Windows에서 동기화 프로그램(Google Drive 등)이나 백신이 파일을 잡고 있으면 바꿔치기가
    거부되므로(PermissionError), 잠깐씩 다시 시도한 뒤 그래도 안 되면 직접 씀."""
    data = json.dumps(items, ensure_ascii=False, indent=2)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    for attempt in range(5):
        try:
            tmp.replace(f)
            return
        except OSError:
            time.sleep(0.05 * (attempt + 1))
    f.write_text(data, encoding="utf-8")
    try:
        tmp.unlink()
    except OSError:
        pass


def _storage_guard(fn):
    """단어장·기록 쓰기가 실패하면 원인을 담은 500 응답을 보냄 (토스트에 그대로 표시됨)."""
    def fail(e: Exception):
        # 코어 SDK의 실제 모양이 스텁·가이드와 달라 실패하는 경우가 있어, 진단용으로 실제 속성 목록을 함께 보냄
        try:
            attrs = ", ".join(a for a in dir(sdk) if not a.startswith("_"))
        except Exception:  # noqa: BLE001
            attrs = "?"
        raise HTTPException(
            status_code=500,
            detail=f"서재 데이터를 쓰지 못했습니다 ({type(e).__name__}: {e}) [sdk: {type(sdk).__name__} - {attrs}]",
        )

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except HTTPException:
                raise
            except Exception as e:  # noqa: BLE001
                fail(e)
    else:
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except HTTPException:
                raise
            except Exception as e:  # noqa: BLE001
                fail(e)
    return wrapper


def _read_vocab() -> List[Dict[str, Any]]:
    return _load_list("vocab")


def _write_vocab(items: List[Dict[str, Any]]) -> None:
    _save_list("vocab", items)


def _same_entry(it: Dict[str, Any], term: str, paper_id: str) -> bool:
    return it.get("term") == term and str(it.get("paper_id", "")) == paper_id


@router.get("/vocab", level=2)
def get_vocab(paper_id: str = ""):
    """서재 漢字 수첩 목록 (최근 저장 순). paper_id를 주면 그 논문 것만."""
    items = _read_vocab()
    if paper_id:
        items = [it for it in items if str(it.get("paper_id", "")) == str(paper_id)]
    return {"status": "ok", "items": items}


@router.post("/vocab", level="3a")
@_storage_guard
async def save_vocab(request: Request):
    """선택한 한자/단어를 서재 漢字 수첩에 저장합니다. 같은 논문에 같은 단어가 있으면 맨 위로 갱신."""
    body = await request.json() if hasattr(request, "json") else {}
    new_item = {
        "term": _normalize_cjk(str(body.get("term") or "").strip()),
        "reading": str(body.get("reading") or "").strip(),
        "meaning": str(body.get("meaning") or "").strip(),
        "paper_id": str(body.get("paper_id") or ""),
        "paper_title": str(body.get("paper_title") or ""),
        "added_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    items = _read_vocab()
    if new_item["term"]:
        items = [it for it in items if not _same_entry(it, new_item["term"], new_item["paper_id"])]
        items.insert(0, new_item)
        _write_vocab(items)
    return {"status": "ok", "items": items}


@router.delete("/vocab", level="3a")
@_storage_guard
def delete_vocab(term: str = "", paper_id: str = ""):
    """漢字 수첩에서 한 항목을 지웁니다 (term + paper_id로 식별)."""
    term = _normalize_cjk(term.strip())
    items = _read_vocab()
    kept = [it for it in items if not _same_entry(it, term, str(paper_id))]
    if len(kept) != len(items):
        _write_vocab(kept)
    return {"status": "ok", "removed": len(items) - len(kept), "items": kept}


# ── 최근 조회 기록 ────────────────────────────────────────────────────────
# PDF에서 드래그해 찾은 것만 기록 (검색창 입력은 제외). 같은 논문의 같은 항목은 맨 위로 올리고 횟수 증가.
HISTORY_LIMIT = 300


@router.get("/history", level=2)
def get_history(paper_id: str = ""):
    """최근 조회 기록 (최근 순). paper_id를 주면 그 논문 것만."""
    items = _load_list("history")
    if paper_id:
        items = [it for it in items if str(it.get("paper_id", "")) == str(paper_id)]
    return {"status": "ok", "items": items}


@router.post("/history", level="3a")
@_storage_guard
async def add_history(request: Request):
    body = await request.json() if hasattr(request, "json") else {}
    term = _normalize_cjk(str(body.get("term") or "").strip())
    if not term:
        return {"status": "ok", "recorded": False}
    paper_id = str(body.get("paper_id") or "")
    items = _load_list("history")
    old = next((it for it in items if _same_entry(it, term, paper_id)), None)
    entry = {
        "term": term,
        "reading": str(body.get("reading") or "").strip(),
        "meaning": str(body.get("meaning") or "").strip(),
        "paper_id": paper_id,
        "paper_title": str(body.get("paper_title") or ""),
        "count": int(old.get("count") or 1) + 1 if old else 1,
        "first_at": old.get("first_at") if old else None,
        "last_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    entry["first_at"] = entry["first_at"] or entry["last_at"]
    items = [entry] + [it for it in items if it is not old][: HISTORY_LIMIT - 1]
    _save_list("history", items)
    return {"status": "ok", "recorded": True, "count": entry["count"]}


@router.delete("/history", level="3a")
@_storage_guard
def clear_history(paper_id: str = ""):
    """기록 지우기. paper_id를 주면 그 논문 것만, 없으면 전부."""
    items = _load_list("history")
    kept = [it for it in items if paper_id and str(it.get("paper_id", "")) != str(paper_id)]
    if len(kept) != len(items):
        _save_list("history", kept)
    return {"status": "ok", "removed": len(items) - len(kept), "items": kept}
