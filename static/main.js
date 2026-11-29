/*!
 * 페퍼: 簡易字典 (pepper v0.3.11) - MIT License, Copyright (c) 2026 다나 & 페퍼
 * Hanja dictionary data (data/hanja_db.json, served via /dict) derived from libhangul (data/hanja/hanja.txt):
 * Copyright (c) 2005, 2006 Choe Hwanjin. All rights reserved. (3-Clause BSD License)
 */
/**
 * Paperdana 페퍼: 簡易字典 (pepper) - 프론트엔드 모듈 (API v1)
 *
 * 핵심 설계 및 결함 방지 아키텍처:
 * 1. 메인 화면 우측 사이드바(right_rail)와 PDF 리더 상단 툴바(reader_toolbar) 양쪽 모두에 진입점을 등록합니다.
 * 2. Paperdana 코어가 define 콜백을 지연 호출(Lazy invocation)하더라도 PDF 리더 내 드래그가 즉시 작동하도록
 *    스크립트 로드 시점에 즉시 캡처 단계(Capture Phase, window/document/iframe)와 selectionchange 이벤트를 감시합니다.
 * 3. PDF.js 텍스트 레이어(#readerPdfPane 또는 내부 iframe)에서 stopPropagation()이 호출되거나,
 *    마우스 업 직후 코어 하이라이터가 선택 영역을 초기화하더라도 드래그 도중 캐시된 한자 선택 영역으로 100% 작동합니다.
 * 4. 한글(HWP)·LaTeX PDF 특유의 호환용 한자(U+F900~U+FAFF)를 NFKC 정규화로 표준 한자로 변환하고,
 * 5. 사전 원본은 data/hanja_db.json 하나뿐입니다. 시작 시 백엔드 /dict에서 압축본을 한 번 받아 메모리에 두고,
 *    이후 조회는 네트워크 없이 즉시 처리합니다. 받기 전에는 백엔드 /lookup·/search로 조회합니다.
 */
'use strict';

let __pepperApi = null;
const __PEPPER_ADDON_ID = 'pepper';
const __PEPPER_VERSION = '0.3.11'; // tools/bump_version.py가 addon.json과 동기화
const __PEPPER_ICON_PNG = '/static/addons/pepper/icon.png?v=' + __PEPPER_VERSION;
const __PEPPER_NAVER_URL = 'https://hanja.dict.naver.com/#/search?query=';
const __PEPPER_CJK_RE = new RegExp('[\\u2E80-\\u2FD5\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uF900-\\uFAFF]');

// 사전 데이터: __pepperLoadDict()가 백엔드 /dict에서 받아 채웁니다 (원본: data/hanja_db.json)
let __PEPPER_CHARS = null;
let __PEPPER_COMPOUNDS = null;
let __PEPPER_VARIANTS = {}; // {한자: [trad, jold, simp, jnew, other]} - router._resolve_chars와 같은 규칙
let __pepperDictPromise = null;

let __pepperLookupSeq = 0; // 드래그 조회 순번: 늦게 온 응답이 새 팝업을 덮지 않게 함

function __pepperMaxCjkRun(text) {
  const norm = __pepperNorm(text);
  let best = 0;
  let cur = 0;
  for (let i = 0; i < norm.length; i++) {
    cur = __PEPPER_CJK_RE.test(norm[i]) ? cur + 1 : 0;
    if (cur > best) best = cur;
  }
  return best;
}

async function __pepperFetchJson(path) {
  if (!__pepperApi || typeof __pepperApi.fetch !== 'function') return null;
  try {
    const res = await __pepperApi.fetch(path);
    return res && res.ok ? await res.json() : null;
  } catch (_err) {
    return null;
  }
}

function __pepperDictReady() {
  return __PEPPER_CHARS !== null && __PEPPER_COMPOUNDS !== null;
}

function __pepperLoadDict() {
  if (__pepperDictReady()) return Promise.resolve(true);
  if (__pepperDictPromise) return __pepperDictPromise;
  if (!__pepperApi || typeof __pepperApi.fetch !== 'function') return Promise.resolve(false);
  __pepperDictPromise = (async () => {
    try {
      const res = await __pepperApi.fetch('/dict');
      if (!res || !res.ok) throw new Error(`HTTP ${res ? res.status : '?'}`);
      const data = await res.json();
      if (!data || typeof data.chars !== 'object' || typeof data.compounds !== 'object') {
        throw new Error('invalid /dict payload');
      }
      __PEPPER_CHARS = data.chars;
      __PEPPER_COMPOUNDS = data.compounds;
      __PEPPER_VARIANTS = data.variants && typeof data.variants === 'object' ? data.variants : {};
      return true;
    } catch (_err) {
      __pepperDictPromise = null; // 다음 조회 때 다시 시도
      return false;
    }
  })();
  return __pepperDictPromise;
}

let __pepperSettings = {
  auto_selection_tooltip: 'true',
  record_history: 'true'
};
let __pepperPopoverEl = null;
let __pepperLastSig = '';
let __pepperLastAt = 0;
let __pepperPointerX = 320;
let __pepperPointerY = 180;
let __pepperPointerDown = false;
let __pepperLastDown = null; // { target, time } - 검색 팝업을 누른 버튼 옆에 띄우는 데 씀
let __pepperSelTimer = null;
let __pepperCachedDragSel = null;
let __pepperDragArmed = false; // 실제 본문 드래그/선택 제스처가 시작되었을 때만 true
let __pepperActiveDoc = null;
let __pepperActiveFrame = null;

function __pepperEsc(str) {
  const s = String(str == null ? '' : str);
  if (__pepperApi && typeof __pepperApi.esc === 'function') {
    return __pepperApi.esc(s);
  }
  return s
    .split('&').join('&amp;')
    .split('<').join('&lt;')
    .split('>').join('&gt;')
    .split('"').join('&quot;')
    .split("'").join('&#39;');
}

function __pepperNorm(text) {
  try {
    return String(text || '').normalize('NFKC');
  } catch (_e) {
    return String(text || '');
  }
}

function __pepperCharFromTuple(ch, entry) {
  const isShortTuple = entry.length <= 3;
  return {
    hanja: ch,
    hun: entry[0] || '',
    eum: entry[1] || '',
    radical: isShortTuple ? '' : (entry[2] || ''),
    strokes: isShortTuple ? 0 : (entry[3] || 0),
    meaning: isShortTuple ? (entry[2] || '') : (entry[4] || '')
  };
}

// 이체자 목록: [{char, kind}] - 같은 글자는 종류를 합침 (router._variant_list와 같음)
function __pepperVariantList(ch) {
  const row = __PEPPER_VARIANTS[ch];
  if (!row) return [];
  const labels = ['정자', '정자', '간체', '신자체', '이체'];
  const kinds = {};
  const order = [];
  row.forEach((chars, i) => {
    for (const c of String(chars || '')) {
      if (!kinds[c]) { kinds[c] = []; order.push(c); }
      if (kinds[c].indexOf(labels[i]) === -1) kinds[c].push(labels[i]);
    }
  });
  return order.map((c) => ({ char: c, kind: kinds[c].join('·') }));
}

// 훈이 없는 글자(간체·신자체 등)는 훈이 있는 정자 항목으로 대신 보여 줌 (router._resolve_chars와 같음)
function __pepperResolveChar(ch) {
  const own = __PEPPER_CHARS[ch];
  let result = own ? __pepperCharFromTuple(ch, own) : null;
  if (!result || !result.hun) {
    const row = __PEPPER_VARIANTS[ch];
    const orth = [];
    if (row) {
      for (const c of String(row[0] || '')) orth.push([c, '간체']);
      for (const c of String(row[1] || '')) {
        const hit = orth.find((o) => o[0] === c);
        if (hit) hit[1] = '간체·신자체'; else orth.push([c, '신자체']);
      }
    }
    for (const [o, kind] of orth) {
      const t = __PEPPER_CHARS[o];
      if (t && t[0]) {
        const own = result;
        result = Object.assign(__pepperCharFromTuple(ch, t), { via: { char: o, kind } });
        // 풀이는 정자에서 빌리되 부수·획수는 그 글자 자신의 값 (实: 宀 8획, 實: 宀 14획)
        if (own && (own.radical || own.strokes)) {
          result.radical = own.radical;
          result.strokes = own.strokes;
        }
        break;
      }
    }
  }
  if (result) result.variants = __pepperVariantList(ch);
  return result;
}

function __pepperLocalLookup(rawText) {
  if (!__pepperDictReady()) return null;
  const clean = __pepperNorm(rawText).trim();
  const cjkChars = [];
  for (let i = 0; i < clean.length; i++) {
    const ch = __pepperNorm(clean[i]);
    if (__PEPPER_CJK_RE.test(ch) && cjkChars.indexOf(ch) === -1) {
      cjkChars.push(ch);
    }
  }

  const cjkJoined = cjkChars.join('');
  const compounds = [];
  if (__PEPPER_COMPOUNDS[clean]) {
    compounds.push({
      word: clean,
      reading: __PEPPER_COMPOUNDS[clean][0],
      meaning: __PEPPER_COMPOUNDS[clean][1]
    });
  } else if (cjkJoined && __PEPPER_COMPOUNDS[cjkJoined]) {
    compounds.push({
      word: cjkJoined,
      reading: __PEPPER_COMPOUNDS[cjkJoined][0],
      meaning: __PEPPER_COMPOUNDS[cjkJoined][1]
    });
  }

  const compKeys = Object.keys(__PEPPER_COMPOUNDS);
  for (let i = 0; i < compKeys.length; i++) {
    const k = compKeys[i];
    if (k !== clean && k !== cjkJoined && (clean.indexOf(k) !== -1 || (cjkJoined && cjkJoined.indexOf(k) !== -1))) {
      compounds.push({
        word: k,
        reading: __PEPPER_COMPOUNDS[k][0],
        meaning: __PEPPER_COMPOUNDS[k][1]
      });
    }
  }

  const characters = cjkChars.map((ch) => {
    const resolved = __pepperResolveChar(ch);
    if (resolved) return resolved;
    return {
      hanja: ch,
      hun: '사전 확장 조회',
      eum: '-',
      radical: '-',
      strokes: 0,
      meaning: '아래 네이버 한자사전 링크에서 상세 고전 자전 풀이를 확인할 수 있습니다.'
    };
  });

  return {
    query: rawText,
    compounds: compounds,
    characters: characters
  };
}

function __pepperLocalSearch(keyword) {
  if (!__pepperDictReady()) return null;
  const q = __pepperNorm(keyword).trim();
  if (!q) {
    return { compounds: [], characters: [] };
  }
  const compounds = [];
  const compKeys = Object.keys(__PEPPER_COMPOUNDS);
  for (let i = 0; i < compKeys.length; i++) {
    const k = compKeys[i];
    const val = __PEPPER_COMPOUNDS[k];
    if (k.indexOf(q) !== -1 || val[0].indexOf(q) !== -1 || val[1].indexOf(q) !== -1) {
      compounds.push({ word: k, reading: val[0], meaning: val[1] });
      if (compounds.length >= 6) break;
    }
  }

  const characters = [];
  const charKeys = Object.keys(__PEPPER_CHARS);
  for (let i = 0; i < charKeys.length; i++) {
    const k = charKeys[i];
    const val = __PEPPER_CHARS[k];
    const isShortTuple = val.length <= 3;
    const meaningStr = isShortTuple ? (val[2] || '') : (val[4] || '');
    const eumClean = (val[1] || '').split('(').join(' ').split(')').join(' ').split(',').join(' ');
    const eumTokens = eumClean.split(' ');
    if (
      k === q ||
      q.indexOf(k) !== -1 ||
      val[1] === q ||
      eumTokens.indexOf(q) !== -1 ||
      (val[0] || '').indexOf(q) !== -1 ||
      meaningStr.indexOf(q) !== -1
    ) {
      characters.push({
        hanja: k,
        hun: val[0] || '',
        eum: val[1] || '',
        radical: isShortTuple ? '' : (val[2] || ''),
        strokes: isShortTuple ? 0 : (val[3] || 0),
        meaning: meaningStr
      });
      if (characters.length >= 16) break;
    }
  }

  return { compounds: compounds, characters: characters };
}

async function __pepperSyncSettings() {
  if (!__pepperApi || !__pepperApi.settings || typeof __pepperApi.settings.get !== 'function') return;
  try {
    const s = await __pepperApi.settings.get();
    if (s && typeof s === 'object') {
      __pepperSettings = {
        auto_selection_tooltip: s.auto_selection_tooltip !== 'false' ? 'true' : 'false',
        record_history: s.record_history !== 'false' ? 'true' : 'false'
      };
    }
  } catch (_err) {
    // 기본값 유지
  }
}

function __pepperOpenNaver(query) {
  const cleanChars = [];
  const norm = __pepperNorm(query);
  for (let i = 0; i < norm.length; i++) {
    if (__PEPPER_CJK_RE.test(norm[i])) cleanChars.push(norm[i]);
  }
  const finalQuery = cleanChars.length > 0 ? cleanChars.join('') : String(query || '').trim();
  const url = __PEPPER_NAVER_URL + encodeURIComponent(finalQuery);
  window.open(url, '_blank', 'noopener,noreferrer');
}

function __pepperHidePopover() {
  if (__pepperPopoverEl) {
    const ws = __pepperPopoverEl.querySelector && __pepperPopoverEl.querySelector('.addon-pepper-workspace');
    if (ws && typeof ws.__pepperCleanup === 'function') {
      ws.__pepperCleanup();
    }
    __pepperPopoverEl.style.display = 'none';
    __pepperPopoverEl.style.visibility = '';
    __pepperPopoverEl.dataset.mode = '';
    __pepperPopoverEl.dataset.dragged = '';
    __pepperPopoverEl.classList.remove('is-reader-panel');
  }
}

function __pepperEnsurePopover() {
  const mountRoot = document.fullscreenElement || document.body;
  if (__pepperPopoverEl && mountRoot && mountRoot.contains(__pepperPopoverEl)) {
    return __pepperPopoverEl;
  }
  if (!__pepperPopoverEl) {
    __pepperPopoverEl = document.createElement('div');
    // paperdana-floating-surface: 코어 공용 플로팅 텍스처 클래스 (코어 v0.10.113 이후 패치부터 동작,
    // 그 전에는 style.css의 동일 규칙이 텍스처를 입힘)
    __pepperPopoverEl.className = 'addon-pepper-popover paperdana-floating-surface';
    __pepperPopoverEl.style.display = 'none';
  }
  if (mountRoot) {
    mountRoot.appendChild(__pepperPopoverEl);
  }
  return __pepperPopoverEl;
}

// ── 漢字 수첩 (내부 이름: vocab) ────────────────────────────────────────────────────────────────
// 저장 위치: 백엔드 /vocab (서재 데이터 폴더의 vocab.json). term + paper_id가 같으면 같은 항목.
let __pepperVocab = [];
let __pepperVocabKeys = new Set();
let __pepperVocabPainters = new Set(); // 열려 있는 수첩 뷰(인스펙터·리더 팝오버) 갱신 함수들

function __pepperNotifyVocabPainters() {
  __pepperVocabPainters.forEach((fn) => {
    try { fn(); } catch (_err) { /* 무시 */ }
  });
}

function __pepperVocabKey(term, paperId) {
  return `${paperId || ''}\u0001${term}`;
}

function __pepperSetVocab(items) {
  __pepperVocab = Array.isArray(items) ? items : [];
  __pepperVocabKeys = new Set(__pepperVocab.map((it) => __pepperVocabKey(it.term, it.paper_id)));
  __pepperNotifyVocabPainters();
}

async function __pepperLoadVocab() {
  const data = await __pepperFetchJson('/vocab');
  if (data && Array.isArray(data.items)) __pepperSetVocab(data.items);
}

function __pepperIsReaderOpen() {
  if (typeof document !== 'undefined') {
    const modal = document.getElementById('readerModal');
    if (modal && modal.classList.contains('active') && modal.style.display !== 'none') return true;
  }
  try {
    const r = __pepperApi && __pepperApi.reader;
    const p = r && typeof r.getCurrentPaper === 'function' ? r.getCurrentPaper() : null;
    return !!(p && (p.id != null || p.paperId != null));
  } catch (_err) {
    return false;
  }
}

function __pepperCurrentPaper() {
  try {
    const r = __pepperApi && __pepperApi.reader;
    const paper = r && typeof r.getCurrentPaper === 'function' ? r.getCurrentPaper() : null;
    if (paper) {
      const id = paper.id != null ? paper.id : paper.paperId;
      return { id: id != null ? String(id) : '', title: String(paper.title || paper.filename || '') };
    }
  } catch (_err) {
    // 리더가 닫혀 있음
  }
  try {
    const sel = __pepperApi && __pepperApi.selection;
    const ids = sel && typeof sel.paperIds === 'function' ? sel.paperIds() : null;
    if (Array.isArray(ids) && ids.length === 1 && ids[0] != null) {
      const pid = ids[0];
      const pApi = __pepperApi && __pepperApi.paper;
      const p = pApi && typeof pApi.get === 'function' ? pApi.get(pid) : null;
      return {
        id: String(pid),
        title: String((p && (p.title || p.filename)) || '')
      };
    }
  } catch (_err) {
    // 선택 정보 없음
  }
  return { id: '', title: '' };
}

function __pepperIsSaved(term) {
  return __pepperVocabKeys.has(__pepperVocabKey(term, __pepperCurrentPaper().id));
}

// 저장되어 있으면 지우고, 없으면 저장. 화면은 서버 응답을 기다리지 않고 즉시 바꾸고(낙관적 갱신),
// 요청은 순서대로 뒤에서 보낸다. 실패하면 원래대로 되돌리고 onRevert(원래 상태)를 부른다.
let __pepperVocabQueue = Promise.resolve();

async function __pepperToggleVocab(entry, paperOverride, onRevert) {
  if (!__pepperApi || typeof __pepperApi.fetch !== 'function') return null;
  const paper = paperOverride || __pepperCurrentPaper();
  const key = __pepperVocabKey(entry.term, paper.id);
  const saved = __pepperVocabKeys.has(key);
  if (saved) __pepperVocabKeys.delete(key); else __pepperVocabKeys.add(key);

  __pepperVocabQueue = __pepperVocabQueue.then(async () => {
    try {
      const res = saved
        ? await __pepperApi.fetch(`/vocab?term=${encodeURIComponent(entry.term)}&paper_id=${encodeURIComponent(paper.id)}`, { method: 'DELETE' })
        : await __pepperApi.fetch('/vocab', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...entry, paper_id: paper.id, paper_title: paper.title }),
        });
      if (!res || !res.ok) throw new Error(await __pepperErrorText(res));
      const data = await res.json();
      if (__pepperVocabQueue === pending) __pepperSetVocab(data.items); // 마지막 요청의 결과만 반영
    } catch (err) {
      if (saved) __pepperVocabKeys.add(key); else __pepperVocabKeys.delete(key);
      if (typeof onRevert === 'function') onRevert(saved);
      __pepperNotifyVocabPainters();
      if (__pepperApi && typeof __pepperApi.toast === 'function') {
        __pepperApi.toast(`漢字 수첩 ${saved ? '삭제' : '저장'} 실패: ${err.message}`, 'error');
      }
    }
  });
  const pending = __pepperVocabQueue;
  return !saved;
}

// 실패 응답의 원인 (FastAPI HTTPException의 detail) - 없으면 'HTTP 500'
async function __pepperErrorText(res) {
  if (!res) return '응답 없음';
  try {
    const body = await res.json();
    if (body && body.detail) return `HTTP ${res.status} - ${typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)}`;
  } catch (_err) {
    // JSON이 아님
  }
  return `HTTP ${res.status}`;
}

function __pepperStarHtml(key, term) {
  const saved = __pepperIsSaved(term);
  // title을 쓰지 않음: 코어 툴팁 층이 최상위 팝업 아래에 깔려 가려짐 → 화면 낭독기용 aria-label만
  return `<button type="button" class="addon-pepper-star${saved ? ' is-saved' : ''}" data-vocab="${key}"
    aria-label="${saved ? '수첩에서 빼기' : '수첩에 저장'}" aria-pressed="${saved}">${saved ? '★' : '☆'}</button>`;
}

function __pepperCsvCell(v) {
  const str = String(v == null ? '' : v);
  // package.py의 간이 괄호 검사기가 정규식 리터럴 속 따옴표를 문자열로 오인하므로 정규식 대신 문자열 연산 사용
  const needsQuote = ['"', ',', '\n', '\r'].some((c) => str.indexOf(c) !== -1);
  return needsQuote ? '"' + str.split('"').join('""') + '"' : str;
}

// 엑셀에서 한글이 깨지지 않도록 BOM을 붙인 UTF-8 CSV. 앞 두 열(한자, 독음)은 Anki 앞/뒷면으로 바로 쓸 수 있음
function __pepperVocabCsv(items) {
  const rows = [['한자', '독음·훈음', '뜻', '논문', '저장일']].concat(items.map((it) => [
    it.term, it.reading, it.meaning, it.paper_title || (it.paper_id ? `#${it.paper_id}` : ''), String(it.added_at || '').slice(0, 10),
  ]));
  return '﻿' + rows.map((r) => r.map(__pepperCsvCell).join(',')).join('\r\n') + '\r\n';
}

function __pepperDownloadCsv(filename, text) {
  const blob = new Blob([text], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ── 최근 조회 기록 ──────────────────────────────────────────────────────
// PDF에서 드래그해 찾은 것만 백엔드 /history에 기록 (설정 '조회 기록 남기기'로 끌 수 있음)
let __pepperLastHistory = { key: '', at: 0 };

function __pepperHistoryEntry(rawText, data) {
  const comps = (data && data.compounds) || [];
  const chars = ((data && data.characters) || []).filter((c) => c.eum && c.eum !== '-');
  if (data && data.loading) return null;
  if (comps.length) {
    const c = comps[0];
    return { term: c.word, reading: String(c.reading || '').split('/').join(' · '), meaning: String(c.meaning || '').trim() };
  }
  if (chars.length === 1) {
    const c = chars[0];
    return { term: c.hanja, reading: `${c.hun || ''} ${c.eum || ''}`.trim(), meaning: String(c.meaning || '').trim() };
  }
  if (chars.length > 1) {
    return { term: chars.map((c) => c.hanja).join(''), reading: chars.map((c) => c.eum).join(' '), meaning: '' };
  }
  return null;
}

function __pepperRecordHistory(rawText, data) {
  if (__pepperSettings.record_history === 'false') return;
  if (!__pepperApi || typeof __pepperApi.fetch !== 'function') return;
  const entry = __pepperHistoryEntry(rawText, data);
  if (!entry) return;
  const paper = __pepperCurrentPaper();
  const key = __pepperVocabKey(entry.term, paper.id);
  const now = Date.now();
  if (key === __pepperLastHistory.key && now - __pepperLastHistory.at < 10000) return; // 같은 것을 연달아 드래그
  __pepperLastHistory = { key, at: now };
  __pepperApi.fetch('/history', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...entry, paper_id: paper.id, paper_title: paper.title }),
  }).catch(() => {});
}

function __pepperAgo(iso) {
  const t = Date.parse(iso || '');
  if (!t) return '';
  const min = Math.floor((Date.now() - t) / 60000);
  if (min < 1) return '방금';
  if (min < 60) return `${min}분 전`;
  if (min < 60 * 24) return `${Math.floor(min / 60)}시간 전`;
  if (min < 60 * 24 * 30) return `${Math.floor(min / 1440)}일 전`;
  return String(iso).slice(0, 10);
}

// ── 통합 사전 검색 + 漢字 수첩/최근 기록 뷰 (인스펙터 패널 & 리더 팝오버 공용) ──
function __pepperMountWorkspace(container, opts) {
  const options = opts || {};
  const isPopover = !!options.isPopover;
  let wrap = container.querySelector('.addon-pepper-workspace');

  if (!wrap) {
    let view = options.initialView === 'history' ? 'history' : 'vocab';
    let paper = __pepperCurrentPaper();
    let lastPaperId = paper.id;
    let scope = paper.id ? 'paper' : 'all';
    let history = [];
    let searchSeq = 0;

    container.innerHTML = `
      <div class="addon-pepper-workspace${isPopover ? ' is-popover' : ' is-inspector'}">
        <div class="addon-pepper-search-bar">
          <div class="addon-pepper-search-input-wrap">
            <input type="text" class="form-input addon-pepper-input-sm" data-role="search-input"
                   placeholder="한자 또는 한글 독음·훈 검색" aria-label="한자 또는 독음 검색" autocomplete="off" />
            <button type="button" class="addon-pepper-search-clear" data-role="search-clear"
                    aria-label="검색어 지우기" style="display: none;">✕</button>
          </div>
        </div>
        <div class="addon-pepper-search-stage" data-role="search-stage" style="display: none;">
          <div class="addon-pepper-quick-res" data-role="search-res"></div>
        </div>
        <div class="addon-pepper-vocab" data-role="vocab-stage">
          <div class="addon-pepper-vocab-views" role="tablist">
            <button type="button" data-view="vocab" role="tab">漢字 수첩</button>
            <button type="button" data-view="history" role="tab">최근 찾은 한자</button>
          </div>
          <div class="addon-pepper-vocab-bar">
            <div class="addon-pepper-vocab-scope" role="tablist">
              <button type="button" data-scope="paper" role="tab">현재 논문</button>
              <button type="button" data-scope="all" role="tab">전체</button>
            </div>
            <button type="button" class="addon-pepper-vocab-export">CSV 내보내기</button>
            <button type="button" class="addon-pepper-vocab-clear">기록 지우기</button>
          </div>
          <div class="addon-pepper-vocab-meta"></div>
          <div class="addon-pepper-vocab-list"></div>
        </div>
      </div>
    `;
    wrap = container.querySelector('.addon-pepper-workspace');

    const inputEl = wrap.querySelector('[data-role="search-input"]');
    const clearSearchBtn = wrap.querySelector('[data-role="search-clear"]');
    const searchStage = wrap.querySelector('[data-role="search-stage"]');
    const searchRes = wrap.querySelector('[data-role="search-res"]');
    const vocabStage = wrap.querySelector('[data-role="vocab-stage"]');

    const inScope = (items) => (scope === 'paper' && paper.id
      ? items.filter((it) => String(it.paper_id || '') === paper.id)
      : items);
    const visible = () => inScope(view === 'vocab' ? __pepperVocab : history);

    const loadHistory = async () => {
      const data = await __pepperFetchJson('/history');
      history = data && Array.isArray(data.items) ? data.items : [];
      paint();
    };

    const runSearch = async () => {
      const q = inputEl.value.trim();
      clearSearchBtn.style.display = q ? 'inline-flex' : 'none';
      if (!q) {
        searchStage.style.display = 'none';
        searchRes.innerHTML = '';
        vocabStage.style.display = 'flex';
        paint();
        return;
      }

      vocabStage.style.display = 'none';
      searchStage.style.display = 'flex';
      const mySeq = ++searchSeq;

      const isCjk = __PEPPER_CJK_RE.test(__pepperNorm(q));
      let data = await __pepperFetchJson(`${isCjk ? '/lookup' : '/search'}?q=${encodeURIComponent(q)}`);
      if (mySeq !== searchSeq || inputEl.value.trim() !== q) return;
      if (!data) data = isCjk ? __pepperLocalLookup(q) : __pepperLocalSearch(q);
      if (!data) {
        __pepperLoadDict();
        data = { compounds: [], characters: [] };
      }

      const chars = (data && data.characters) || [];
      const comps = (data && data.compounds) || [];
      if (chars.length === 0 && comps.length === 0) {
        searchRes.innerHTML = `
          <div class="addon-pepper-empty">
            내장 결과가 없습니다.
            <button type="button" class="addon-pepper-naver-link" data-role="naver-fallback">네이버 사전 열기 ↗</button>
          </div>
        `;
        const fb = searchRes.querySelector('[data-role="naver-fallback"]');
        if (fb) fb.addEventListener('click', () => __pepperOpenNaver(q));
        return;
      }
      __pepperRenderLookupContent(searchRes, q, data, { hideBrand: true });
    };

    inputEl.addEventListener('input', () => {
      runSearch();
    });

    inputEl.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        runSearch();
      } else if (ev.key === 'Escape' && inputEl.value) {
        ev.stopPropagation();
        inputEl.value = '';
        runSearch();
      }
    });

    clearSearchBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      inputEl.value = '';
      runSearch();
      inputEl.focus();
    });

    wrap.querySelectorAll('[data-view]').forEach((b) => b.addEventListener('click', () => {
      view = b.dataset.view;
      paint();
      if (view === 'history') loadHistory();
    }));

    wrap.querySelectorAll('[data-scope]').forEach((b) => b.addEventListener('click', () => {
      scope = b.dataset.scope;
      paint();
    }));

    wrap.querySelector('.addon-pepper-vocab-export').addEventListener('click', () => {
      const items = visible();
      if (!items.length) return;
      const date = new Date().toISOString().slice(0, 10);
      __pepperDownloadCsv(`hanja_sucheop_${scope === 'paper' && paper.id ? `paper${paper.id}` : 'all'}_${date}.csv`, __pepperVocabCsv(items));
    });

    wrap.querySelector('.addon-pepper-vocab-clear').addEventListener('click', async () => {
      const onlyPaper = scope === 'paper' && paper.id;
      const ok = typeof __pepperApi.confirm === 'function'
        ? await __pepperApi.confirm({
          title: '조회 기록 지우기',
          body: onlyPaper ? `'${paper.title || `논문 #${paper.id}`}'에서 찾은 기록을 지웁니다.` : '모든 논문의 조회 기록을 지웁니다.',
          confirmText: '지우기',
          danger: true,
        })
        : true;
      if (!ok) return;
      const res = await __pepperApi.fetch(`/history${onlyPaper ? `?paper_id=${encodeURIComponent(paper.id)}` : ''}`, { method: 'DELETE' })
        .catch(() => null);
      if (res && res.ok) {
        history = (await res.json()).items || [];
        paint();
      }
    });

    wrap.querySelector('.addon-pepper-vocab-list').addEventListener('click', async (ev) => {
      const del = ev.target.closest && ev.target.closest('[data-del]');
      const star = ev.target.closest && ev.target.closest('[data-hstar]');
      if (del && view === 'vocab') {
        ev.stopPropagation();
        const it = visible()[Number(del.dataset.del)];
        if (!it) return;
        const before = __pepperVocab;
        __pepperSetVocab(before.filter((x) => !(x.term === it.term && String(x.paper_id || '') === String(it.paper_id || ''))));
        __pepperVocabQueue = __pepperVocabQueue.then(async () => {
          const res = await __pepperApi.fetch(`/vocab?term=${encodeURIComponent(it.term)}&paper_id=${encodeURIComponent(it.paper_id || '')}`, { method: 'DELETE' })
            .catch(() => null);
          if (res && res.ok) {
            __pepperSetVocab((await res.json()).items);
          } else {
            __pepperSetVocab(before);
            if (typeof __pepperApi.toast === 'function') __pepperApi.toast(`漢字 수첩 삭제 실패: ${await __pepperErrorText(res)}`, 'error');
          }
        });
        return;
      }
      if (star && view === 'history') {
        ev.stopPropagation();
        const it = visible()[Number(star.dataset.hstar)];
        if (!it) return;
        await __pepperToggleVocab(
          { term: it.term, reading: it.reading || '', meaning: it.meaning || '' },
          { id: String(it.paper_id || ''), title: it.paper_title || '' },
        );
        paint();
        return;
      }
      const row = ev.target.closest && ev.target.closest('[data-lookup-term]');
      if (row && row.dataset.lookupTerm) {
        inputEl.value = row.dataset.lookupTerm;
        runSearch();
      }
    });

    const paint = () => {
      if (!wrap.isConnected) return;
      const curPaper = __pepperCurrentPaper();
      if (curPaper.id !== lastPaperId) {
        lastPaperId = curPaper.id;
        paper = curPaper;
        scope = paper.id ? 'paper' : 'all';
      } else {
        paper = curPaper;
        if (!paper.id && scope === 'paper') scope = 'all';
      }

      wrap.querySelectorAll('[data-view]').forEach((b) => {
        const on = b.dataset.view === view;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-selected', String(on));
      });
      wrap.querySelectorAll('[data-scope]').forEach((b) => {
        const on = b.dataset.scope === scope;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-selected', String(on));
        if (b.dataset.scope === 'paper') b.disabled = !paper.id;
      });
      const items = visible();
      const exportBtn = wrap.querySelector('.addon-pepper-vocab-export');
      const clearBtn = wrap.querySelector('.addon-pepper-vocab-clear');
      exportBtn.style.display = view === 'vocab' ? '' : 'none';
      clearBtn.style.display = view === 'history' ? '' : 'none';
      exportBtn.disabled = items.length === 0;
      clearBtn.disabled = items.length === 0;
      const where = scope === 'paper' && paper.id ? `${paper.title || `논문 #${paper.id}`} · ` : '전체 ';
      wrap.querySelector('.addon-pepper-vocab-meta').textContent = view === 'vocab'
        ? `${where}${items.length}개`
        : `${where}${items.length}개${__pepperSettings.record_history === 'false' ? ' · 기록 꺼짐(설정)' : ''}`;
      const paperLine = (it) => (scope === 'all' && (it.paper_title || it.paper_id)
        ? `<div class="addon-pepper-vocab-paper">${__pepperEsc(it.paper_title || `논문 #${it.paper_id}`)}</div>` : '');
      const empty = view === 'vocab'
        ? (scope === 'paper' ? '이 논문에 저장한 한자가 없습니다.' : '저장한 한자가 없습니다.') + ' 풀이의 ☆를 누르면 여기에 모입니다.'
        : (scope === 'paper' ? '이 논문에서 찾은 기록이 없습니다.' : '찾은 기록이 없습니다.') + ' PDF에서 한자를 드래그하면 여기에 쌓입니다.';
      wrap.querySelector('.addon-pepper-vocab-list').innerHTML = !items.length
        ? `<div class="addon-pepper-hint">${empty}</div>`
        : items.map((it, i) => {
          const saved = __pepperVocabKeys.has(__pepperVocabKey(it.term, it.paper_id));
          const isChar = [...String(it.term || '')].length === 1;
          const action = view === 'vocab'
            ? `<button type="button" class="addon-pepper-vocab-del" data-del="${i}" aria-label="수첩에서 지우기">✕</button>`
            : !isChar ? '' : `<button type="button" class="addon-pepper-star addon-pepper-vocab-del${saved ? ' is-saved' : ''}" data-hstar="${i}"
                aria-label="${saved ? '수첩에서 빼기' : '수첩에 저장'}" aria-pressed="${saved}">${saved ? '★' : '☆'}</button>`;
          const stat = view === 'history'
            ? `<div class="addon-pepper-vocab-paper">${__pepperEsc(__pepperAgo(it.last_at))}${it.count > 1 ? ` · ${it.count}번 찾음` : ''}</div>` : '';
          return `
          <div class="addon-pepper-vocab-item" data-lookup-term="${__pepperEsc(it.term)}">
            <div class="addon-pepper-vocab-main">
              <span class="addon-pepper-word">${__pepperEsc(it.term)}</span>
              <span class="addon-pepper-reading">${__pepperEsc(it.reading)}</span>
            </div>
            ${it.meaning ? `<div class="addon-pepper-meaning">${__pepperEsc(it.meaning)}</div>` : ''}
            ${paperLine(it)}
            ${stat}
            ${action}
          </div>`;
        }).join('');
    };

    wrap.__pepperPaint = paint;
    wrap.__pepperCleanup = () => {
      __pepperVocabPainters.delete(paint);
    };
    __pepperVocabPainters.add(paint);
    paint();
    __pepperLoadVocab();
    if (view === 'history') loadHistory();
  } else if (typeof wrap.__pepperPaint === 'function') {
    wrap.__pepperPaint();
  }

  return wrap;
}

// 서가 우측 인스펙터 패널 열기 (우측 레일 / 런처 진입점)
function __pepperOpenVocabPanel(initialView) {
  if (!__pepperApi || !__pepperApi.inspector || typeof __pepperApi.inspector.open !== 'function') return;
  __pepperHidePopover();
  let currentWrap = null;

  __pepperApi.inspector.open({
    title: '페퍼: 簡易字典',
    onClose: () => {
      if (currentWrap && typeof currentWrap.__pepperCleanup === 'function') {
        currentWrap.__pepperCleanup();
      }
      currentWrap = null;
    },
    render: (container, handle) => {
      const isFirstMount = !container.querySelector('.addon-pepper-workspace');
      currentWrap = __pepperMountWorkspace(container, { isPopover: false, initialView });

      if (isFirstMount && handle && typeof handle.setFooter === 'function') {
        handle.setFooter([
          {
            label: '설정',
            icon: 'bolt',
            kind: 'primary',
            align: 'left',
            onClick: () => {
              if (__pepperApi && typeof __pepperApi.openSettings === 'function') {
                __pepperApi.openSettings();
              } else if (typeof window !== 'undefined' && window.Addons && typeof window.Addons.openSettings === 'function') {
                window.Addons.openSettings(__PEPPER_ADDON_ID);
              }
            }
          },
          {
            label: '앱 정보',
            icon: 'info',
            kind: 'secondary',
            align: 'left',
            onClick: () => {
              if (__pepperApi && typeof __pepperApi.openInfo === 'function') {
                __pepperApi.openInfo();
              } else if (typeof window !== 'undefined' && window.Addons && typeof window.Addons.openInfo === 'function') {
                window.Addons.openInfo(__PEPPER_ADDON_ID);
              }
            }
          },
          {
            label: '닫기',
            kind: 'secondary',
            align: 'right',
            onClick: () => {
              if (handle && typeof handle.close === 'function') {
                handle.close();
              } else if (__pepperApi && __pepperApi.inspector && typeof __pepperApi.inspector.close === 'function') {
                __pepperApi.inspector.close();
              }
            }
          }
        ]);
      }
    },
  });
}

function __pepperRenderLookupContent(targetContainer, rawText, data, opts) {
  const hideBrand = !!(opts && opts.hideBrand);
  const compounds = (data && data.compounds) || [];
  const characters = (data && data.characters) || [];

  const vocabEntries = {}; // data-vocab 키 → 저장할 항목
  const canSave = !!(__pepperApi && typeof __pepperApi.fetch === 'function');
  const compHtml = compounds.slice(0, 3).map((c) => {
    const reading = String(c.reading || '').split('/').join(' · ');
    const meaning = String(c.meaning || '').trim();
    const tag = String(c.category || '').trim();
    return `
    <div class="addon-pepper-comp">
      <div class="addon-pepper-comp-head">
        <span class="addon-pepper-word">${__pepperEsc(c.word)}</span>
        <span class="addon-pepper-reading">${__pepperEsc(reading)}</span>
        ${tag && !meaning ? `<span class="addon-pepper-comp-tag">${__pepperEsc(tag)}</span>` : ''}
      </div>
      ${meaning ? `<div class="addon-pepper-meaning">${__pepperEsc(meaning)}</div>` : ''}
    </div>
  `;
  }).join('');
  // 漢字 수첩에는 글자만 담음 (한자어 줄에는 ☆ 없음 - 한자어는 독음 참고용)

  const charHtml = characters.map((ch, hi) => {
    const rawRad = ch.radical && ch.radical !== '-' ? String(ch.radical) : '';
    const radText = ch.strokes && ch.strokes > 0
      ? `${__pepperEsc(rawRad)} · ${__pepperEsc(String(ch.strokes))}획`
      : __pepperEsc(rawRad);
    const primaryHuneum = `${ch.hun || ''} ${ch.eum || ''}`.trim();
    const rawMeaning = String(ch.meaning || '').trim();
    const showDesc = rawMeaning && rawMeaning !== primaryHuneum;
    const known = ch.eum && ch.eum !== '-';
    const variants = (ch.variants || []).filter((v) => !(ch.via && v.char === ch.via.char && v.kind === '정자'));
    const variantsHtml = variants.length
      ? `<div class="addon-pepper-char-var">${variants.slice(0, 4).map((v) => `${__pepperEsc(v.kind)} <span class="addon-pepper-var-glyph">${__pepperEsc(v.char)}</span>`).join(' · ')}</div>`
      : '';
    if (known) vocabEntries[`h${hi}`] = { term: ch.hanja, reading: primaryHuneum, meaning: rawMeaning };
    return `
      <div class="addon-pepper-char-row">
        <span class="addon-pepper-char-glyph">${__pepperEsc(ch.hanja)}</span>
        <div class="addon-pepper-char-body">
          <span class="addon-pepper-huneum">${__pepperEsc(ch.hun)} <strong>${__pepperEsc(ch.eum)}</strong></span>
          ${radText ? `<span class="addon-pepper-rad">${radText}</span>` : ''}
          ${ch.via ? `<div class="addon-pepper-char-via">${__pepperEsc(ch.via.kind)} → 정자 <strong>${__pepperEsc(ch.via.char)}</strong>의 풀이</div>` : ''}
          ${showDesc ? `<div class="addon-pepper-char-desc">${__pepperEsc(rawMeaning)}</div>` : ''}
          ${variantsHtml}
        </div>
        ${canSave && known ? __pepperStarHtml(`h${hi}`, ch.hanja) : ''}
      </div>
    `;
  }).join('');

  const emptyHtml = (compounds.length === 0 && characters.length === 0)
    ? (data && data.loading
      ? `<div class="addon-pepper-empty">사전을 불러오는 중입니다…</div>`
      : `<div class="addon-pepper-empty">내장 옥편에 없는 글자입니다.</div>`)
    : '';

  targetContainer.innerHTML = `
    <div class="addon-pepper-pop-body">
      ${compHtml}
      ${charHtml ? `<div class="addon-pepper-char-list">${charHtml}</div>` : ''}
      ${emptyHtml}
    </div>
    <div class="addon-pepper-pop-foot${hideBrand ? ' is-compact' : ''}">
      ${hideBrand ? '' : `<span class="addon-pepper-foot-brand">
        <img class="addon-pepper-foot-icon" src="${__PEPPER_ICON_PNG}" alt="" onerror="this.style.display='none'" />
        <span class="addon-pepper-foot-label">페퍼: 簡易字典</span>
      </span>`}
      <button type="button" class="addon-pepper-naver-link" data-naver-query="${__pepperEsc(rawText)}">네이버 사전 ↗</button>
    </div>
  `;

  const bodyEl = targetContainer.querySelector('.addon-pepper-pop-body');
  if (bodyEl) {
    bodyEl.scrollTop = 0;
  }

  targetContainer.querySelectorAll('[data-vocab]').forEach((btn) => {
    btn.addEventListener('click', async (ev) => {
      ev.stopPropagation();
      const entry = vocabEntries[btn.dataset.vocab];
      if (!entry || btn.disabled) return;
      const setStar = (on) => {
        btn.classList.toggle('is-saved', on);
        btn.textContent = on ? '★' : '☆';
        btn.setAttribute('aria-label', on ? '수첩에서 빼기' : '수첩에 저장');
        btn.setAttribute('aria-pressed', String(on));
      };
      const nowSaved = await __pepperToggleVocab(entry, null, setStar);
      if (nowSaved === null) return;
      setStar(nowSaved);
    });
  });

  const naverBtn = targetContainer.querySelector('[data-naver-query]');
  if (naverBtn) {
    naverBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      __pepperOpenNaver(rawText);
      if (!hideBrand) __pepperHidePopover();
    });
  }
}

function __pepperPositionPopover(pop, selInfo) {
  if (!pop) return;
  const vw = Math.max(320, window.innerWidth || document.documentElement.clientWidth || 800);
  const vh = Math.max(240, window.innerHeight || document.documentElement.clientHeight || 600);
  const margin = 14;
  const maxAllowedH = Math.min(340, vh - margin * 2);
  pop.style.maxHeight = `${maxAllowedH}px`;

  const anchorTop = selInfo && selInfo.rect ? selInfo.rect.top : __pepperPointerY - 14;
  const anchorBottom = selInfo && selInfo.rect ? selInfo.rect.bottom : __pepperPointerY + 6;
  const anchorLeft = selInfo && selInfo.rect ? selInfo.rect.left : __pepperPointerX;

  const popRect = pop.getBoundingClientRect();
  const popW = popRect.width || 296;
  const popH = Math.min(popRect.height || 180, maxAllowedH);

  // 좌우 화면 밖 잘림 방지
  const leftPos = Math.min(Math.max(margin, anchorLeft), Math.max(margin, vw - popW - margin));

  // 상하 화면 밖 잘림 방지: 아래 공간이 부족하고 위 공간이 충분하면 드래그 영역 위로 띄움
  let topPos = anchorBottom + 8;
  if (topPos + popH > vh - margin) {
    if (anchorTop - 8 - popH >= margin) {
      topPos = anchorTop - popH - 8;
    } else {
      topPos = Math.max(margin, vh - popH - margin);
    }
  }
  topPos = Math.max(margin, Math.min(topPos, vh - popH - margin));

  pop.style.left = `${Math.round(leftPos)}px`;
  pop.style.top = `${Math.round(topPos)}px`;
}

function __pepperExtractDocSelection(targetDoc, targetFrame) {
  if (!targetDoc) return null;
  try {
    const win = targetDoc.defaultView || (targetFrame && targetFrame.contentWindow) || window;
    if (!win || typeof win.getSelection !== 'function') return null;
    const sel = win.getSelection();
    if (sel && !sel.isCollapsed) {
      const text = sel.toString().trim();
      if (text) {
        const fRect = targetFrame && typeof targetFrame.getBoundingClientRect === 'function'
          ? targetFrame.getBoundingClientRect()
          : { left: 0, top: 0 };
        let rect = null;
        if (sel.rangeCount > 0) {
          const range = sel.getRangeAt(0);
          const r = range.getBoundingClientRect();
          if (r && (r.width > 0 || r.height > 0)) {
            rect = {
              left: fRect.left + r.left,
              top: fRect.top + r.top,
              right: fRect.left + r.right,
              bottom: fRect.top + r.bottom,
              width: r.width,
              height: r.height
            };
          } else {
            const rects = range.getClientRects();
            if (rects && rects.length > 0) {
              const r0 = rects[0];
              rect = {
                left: fRect.left + r0.left,
                top: fRect.top + r0.top,
                right: fRect.left + r0.right,
                bottom: fRect.top + r0.bottom,
                width: r0.width,
                height: r0.height
              };
            }
          }
        }
        return { text: text, rect: rect, time: Date.now() };
      }
    }
  } catch (_e) {
    // 무시
  }
  return null;
}

function __pepperExtractSelection() {
  if (__pepperActiveDoc) {
    return __pepperExtractDocSelection(__pepperActiveDoc, __pepperActiveFrame);
  }
  const topSel = __pepperExtractDocSelection(document, null);
  if (topSel) return topSel;

  const iframes = document.querySelectorAll('iframe');
  for (let i = 0; i < iframes.length; i++) {
    const frame = iframes[i];
    try {
      if (frame.contentDocument) {
        const subSel = __pepperExtractDocSelection(frame.contentDocument, frame);
        if (subSel) return subSel;
      }
    } catch (_err) {
      // 교차 출처 iframe 무시
    }
  }

  return null;
}

async function __pepperHandleTextSelection() {
  if (!__pepperDragArmed) return;
  if (__pepperSettings.auto_selection_tooltip === 'false') return;
  if (__pepperPopoverEl && __pepperPopoverEl.style.display !== 'none' && __pepperPopoverEl.dataset.mode === 'search') {
    return;
  }

  let selInfo = __pepperExtractSelection();
  if ((!selInfo || !selInfo.text) && __pepperCachedDragSel && Date.now() - __pepperCachedDragSel.time < 650) {
    selInfo = __pepperCachedDragSel;
  }
  if (!selInfo || !selInfo.text) return;

  const rawText = selInfo.text.trim();
  const normText = __pepperNorm(rawText);
  if (!normText || normText.length > 24 || !__PEPPER_CJK_RE.test(normText)) return;

  // 이번 드래그 제스처의 선택 영역 조회를 소비 완료로 표시하여,
  // 이후 외부 버튼 클릭이나 검색창 포커스(selectionchange)로 인해 iframe의 남은 선택 영역이 재실행되지 않게 함
  __pepperDragArmed = false;
  if (__pepperSelTimer) {
    clearTimeout(__pepperSelTimer);
    __pepperSelTimer = null;
  }

  const now = Date.now();
  if (rawText === __pepperLastSig && now - __pepperLastAt < 350) return;
  __pepperLastSig = rawText;
  __pepperLastAt = now;
  __pepperCachedDragSel = null;

  const pop = __pepperEnsurePopover();
  pop.classList.remove('is-reader-panel');
  pop.dataset.mode = 'selection';
  pop.dataset.dragged = '';
  pop.style.display = 'flex';
  pop.style.visibility = '';
  const seq = ++__pepperLookupSeq;

  const show = (data) => {
    __pepperRenderLookupContent(pop, rawText, data);
    __pepperPositionPopover(pop, selInfo);
    pop.style.visibility = '';
  };
  const finish = (data) => {
    show(data);
    __pepperRecordHistory(rawText, data);
  };
  const localData = __pepperLocalLookup(rawText);
  const hasBackend = !!(__pepperApi && typeof __pepperApi.fetch === 'function');
  if (localData && (__pepperMaxCjkRun(rawText) < 2 || !hasBackend)) {
    finish(localData);
    return;
  }

  // 한자어(연속 두 글자 이상)는 백엔드가 확장 사전(SQLite)에서 최장 일치로 찾음.
  // 사전을 아직 받지 못했을 때도 백엔드로 조회. 로컬 백엔드는 보통 몇 ms 안에 답하므로
  // 잠깐(250ms) 숨긴 채 기다렸다가 한 번만 그리고, 그보다 늦을 때만 임시 결과를 먼저 보여 줌.
  if (!localData) __pepperLoadDict();
  pop.style.visibility = 'hidden';
  const owns = () => seq === __pepperLookupSeq && pop.dataset.mode === 'selection' && pop.style.display !== 'none';
  const remotePromise = __pepperFetchJson(`/lookup?q=${encodeURIComponent(rawText)}`);
  const early = await Promise.race([remotePromise, new Promise((r) => setTimeout(() => r(undefined), 250))]);
  if (!owns()) return;
  if (early !== undefined) {
    finish(early || localData || { compounds: [], characters: [] });
    return;
  }
  show(localData || { loading: true });
  const remote = await remotePromise;
  if (!owns()) return;
  if (remote) finish(remote);
  else if (!localData) show({ compounds: [], characters: [] });
  else __pepperRecordHistory(rawText, localData); // 백엔드 실패: 이미 보여 준 임시 결과를 기록
}

// 애드온 실행 버튼(우측 레일·런처·리더 도킹바)인지 판별
function __pepperIsTriggerBtn(target) {
  if (!target || typeof target.closest !== 'function') return false;
  return !!target.closest('[data-addon-id="pepper"], [data-addon-launch="pepper"], [data-addon-tile-id="pepper"]');
}

// 리더 도킹바(또는 호출 버튼)의 기준 위치 탐색
function __pepperSearchAnchor() {
  let el = __pepperLastDown && Date.now() - __pepperLastDown.time < 1500
    ? __pepperLastDown.target
    : null;
  if (el && el.nodeType !== 1) el = el.parentElement;
  if (!el || (__pepperPopoverEl && __pepperPopoverEl.contains && __pepperPopoverEl.contains(el))) {
    el = typeof document !== 'undefined'
      ? document.querySelector('#readerDockRail [data-addon-id="pepper"], .btn-addon-reader-toolbar[data-addon-id="pepper"]')
      : null;
  }
  if (!el || el === document.body || el === document.documentElement || typeof el.getBoundingClientRect !== 'function') {
    return null;
  }
  const btn = (el.closest && el.closest('button, [role="button"], a')) || el;
  const btnRect = btn.getBoundingClientRect();
  if (!btnRect.width && !btnRect.height) return null;

  // 1. PDF 리더 우측 세로 도킹바(#readerDockRail): 분할 메모창이 열려 있어도 항상 도킹바 왼쪽(PDF 영역 안쪽)에 배치
  const dockRail = btn.closest && btn.closest('#readerDockRail, .reader-dock-rail');
  if (dockRail) {
    return { kind: 'reader_dock', btn: btnRect, edge: dockRail.getBoundingClientRect() };
  }

  // 2. 그 밖의 툴바/사이드바 컨테이너 탐색
  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;
  let edge = btnRect;
  let kind = 'button';
  for (let node = btn.parentElement; node && node !== document.body; node = node.parentElement) {
    const r = node.getBoundingClientRect();
    if (r.width > 520 && r.height > 120) break;
    if (r.height >= vh * 0.5 && r.width <= 480) {
      edge = r;
      kind = 'vertical_bar';
      break;
    }
    if (r.width >= vw * 0.35 && r.height <= 96) {
      edge = r;
      kind = 'horizontal_bar';
      break;
    }
  }
  return { kind, btn: btnRect, edge };
}

function __pepperPlaceSearchPopover(pop) {
  if (!pop || pop.dataset.dragged === '1') return;
  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;
  const margin = 12;
  const gap = 10;
  const rect = pop.getBoundingClientRect();
  const popW = rect.width || 320;
  const popH = rect.height || 300;
  const anchor = __pepperSearchAnchor();

  let left;
  let top;
  if (!anchor) {
    left = vw - popW - 16;
    top = 56;
  } else if (anchor.kind === 'reader_dock') {
    // PDF 리더 세로 도킹바: 도킹바를 가리지 않고 왼쪽 옆에 정렬
    left = anchor.edge.left - popW - gap;
    top = anchor.edge.top;
  } else if (anchor.kind === 'horizontal_bar') {
    // 가로형 도킹바/툴바: 바의 아래(상단 바) 또는 위(하단 바)에 배치
    left = anchor.btn.left + anchor.btn.width / 2 - popW / 2;
    if (anchor.edge.top + anchor.edge.height / 2 < vh / 2) {
      top = anchor.edge.bottom + gap;
    } else {
      top = anchor.edge.top - popH - gap;
    }
  } else if (anchor.btn.left + anchor.btn.width / 2 > vw / 2) {
    left = anchor.edge.left - popW - gap;
    top = anchor.btn.top;
  } else {
    left = anchor.edge.right + gap;
    top = anchor.btn.top;
  }
  left = Math.min(Math.max(margin, left), Math.max(margin, vw - popW - margin));
  top = Math.min(Math.max(margin, top), Math.max(margin, vh - popH - margin));
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
  pop.style.maxHeight = `${Math.max(240, Math.min(420, vh - Math.round(top) - margin))}px`;
}

function __pepperToggleSearchPopover() {
  __pepperDragArmed = false;
  __pepperCachedDragSel = null;
  if (__pepperSelTimer) {
    clearTimeout(__pepperSelTimer);
    __pepperSelTimer = null;
  }

  const pop = __pepperEnsurePopover();
  if (pop.style.display !== 'none' && pop.dataset.mode === 'search') {
    __pepperHidePopover();
    return;
  }

  const prevWs = pop.querySelector && pop.querySelector('.addon-pepper-workspace');
  if (prevWs && typeof prevWs.__pepperCleanup === 'function') {
    prevWs.__pepperCleanup();
  }

  // 드래그 결과 팝오버(mode='selection')가 화면 구석에 떠 있던 상태에서 전환될 때
  // 이전 좌표 때문에 너비/높이 측정(getBoundingClientRect)이 왜곡되지 않도록 먼저 원점으로 초기화
  pop.style.left = '0px';
  pop.style.top = '0px';
  pop.classList.add('is-reader-panel');
  pop.dataset.mode = 'search';
  pop.dataset.dragged = '';
  pop.style.visibility = '';
  __pepperLookupSeq++;
  pop.style.maxHeight = `${Math.min(420, Math.max(240, window.innerHeight - 72))}px`;
  pop.style.display = 'flex';

  const isDragOn = __pepperSettings.auto_selection_tooltip !== 'false';

  pop.innerHTML = `
    <div class="addon-pepper-search-pop">
      <div class="addon-pepper-search-head" id="pepperPopHeader">
        <span class="addon-pepper-search-title">
          <img class="addon-pepper-foot-icon" src="${__PEPPER_ICON_PNG}" alt="" onerror="this.style.display='none'" />
          페퍼: 簡易字典
        </span>
        <span class="addon-pepper-search-actions">
          <div class="addon-pepper-pop-toggle">
            <span class="addon-pepper-pop-toggle-label">드래그 팝업</span>
            <button type="button"
                    class="pd-switch ${isDragOn ? 'is-on' : ''}"
                    id="pepperPopDragSwitch"
                    role="switch"
                    aria-checked="${isDragOn}"
                    aria-label="드래그 팝업">
              <span class="pd-switch-knob"></span>
            </button>
          </div>
          <button type="button" class="addon-pepper-close-btn" id="pepperQuickClose" aria-label="닫기">✕</button>
        </span>
      </div>
      <div class="addon-pepper-pop-workspace-host" id="pepperPopWorkspaceHost"></div>
    </div>
  `;

  const hostEl = pop.querySelector('#pepperPopWorkspaceHost');
  if (hostEl) {
    __pepperMountWorkspace(hostEl, { isPopover: true });
  }

  __pepperPlaceSearchPopover(pop);

  // 헤더 드래그 이동 지원
  const headerEl = pop.querySelector('#pepperPopHeader');
  const closeBtn = pop.querySelector('#pepperQuickClose');
  const dragSwitch = pop.querySelector('#pepperPopDragSwitch');

  if (headerEl) {
    let dragging = false;
    let dragOffX = 0;
    let dragOffY = 0;
    headerEl.addEventListener('pointerdown', (e) => {
      if ((closeBtn && closeBtn.contains(e.target)) || (dragSwitch && dragSwitch.contains(e.target))) return;
      if (e.target.closest && e.target.closest('.addon-pepper-pop-toggle')) return;
      if (e.button !== undefined && e.button !== 0) return;
      const r = pop.getBoundingClientRect();
      dragOffX = e.clientX - r.left;
      dragOffY = e.clientY - r.top;
      dragging = true;
      if (headerEl.setPointerCapture) {
        try { headerEl.setPointerCapture(e.pointerId); } catch (_err) { /* 무시 */ }
      }
      headerEl.classList.add('is-dragging');
      e.preventDefault();
    });
    headerEl.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const w = pop.offsetWidth || 320;
      const h = pop.offsetHeight || 280;
      const m = 8;
      const left = Math.max(m, Math.min(e.clientX - dragOffX, window.innerWidth - w - m));
      const top = Math.max(m, Math.min(e.clientY - dragOffY, window.innerHeight - h - m));
      pop.style.left = `${Math.round(left)}px`;
      pop.style.top = `${Math.round(top)}px`;
      pop.dataset.dragged = '1';
    });
    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      headerEl.classList.remove('is-dragging');
      if (headerEl.releasePointerCapture) {
        try { headerEl.releasePointerCapture(e.pointerId); } catch (_err) { /* 무시 */ }
      }
    };
    headerEl.addEventListener('pointerup', endDrag);
    headerEl.addEventListener('pointercancel', endDrag);
  }

  // 리더 팝오버 내 '드래그 팝업' 즉시 토글 스위치
  if (dragSwitch) {
    dragSwitch.addEventListener('click', async (ev) => {
      ev.stopPropagation();
      if (dragSwitch.classList.contains('is-pending')) return;
      dragSwitch.classList.add('is-pending');
      const nextVal = !dragSwitch.classList.contains('is-on');
      dragSwitch.classList.toggle('is-on', nextVal);
      dragSwitch.setAttribute('aria-checked', String(nextVal));
      __pepperSettings.auto_selection_tooltip = String(nextVal);

      // 열려 있는 설정 패널의 동일 스위치도 동기화
      document.querySelectorAll('.pd-switch[data-key="auto_selection_tooltip"]').forEach((sw) => {
        sw.classList.toggle('is-on', nextVal);
        sw.setAttribute('aria-checked', String(nextVal));
      });

      try {
        if (__pepperApi && __pepperApi.settings && typeof __pepperApi.settings.set === 'function') {
          await __pepperApi.settings.set({ auto_selection_tooltip: String(nextVal) });
        }
      } catch (err) {
        dragSwitch.classList.toggle('is-on', !nextVal);
        dragSwitch.setAttribute('aria-checked', String(!nextVal));
        __pepperSettings.auto_selection_tooltip = String(!nextVal);
        if (__pepperApi && typeof __pepperApi.toast === 'function') {
          __pepperApi.toast(`저장 실패: ${err.message}`, 'error');
        }
      } finally {
        dragSwitch.classList.remove('is-pending');
      }
    });
  }

  if (closeBtn) {
    closeBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      __pepperHidePopover();
    });
  }

  const inputEl = pop.querySelector('[data-role="search-input"]');
  if (inputEl) {
    inputEl.focus();
  }
}

function __pepperBindDocEvents(doc, win, frameEl) {
  if (!doc || doc.__pepperHanjaBound) return;
  doc.__pepperHanjaBound = true;

  const recordPointer = (ev) => {
    if (typeof ev.clientX === 'number' && typeof ev.clientY === 'number') {
      if (frameEl) {
        const fr = frameEl.getBoundingClientRect();
        __pepperPointerX = fr.left + ev.clientX;
        __pepperPointerY = fr.top + ev.clientY;
      } else {
        __pepperPointerX = ev.clientX;
        __pepperPointerY = ev.clientY;
      }
    }
  };

  const onDown = (ev) => {
    if (!frameEl) __pepperLastDown = { target: ev.target, time: Date.now() };
    recordPointer(ev);

    const inPopover = !!(__pepperPopoverEl && __pepperPopoverEl.style.display !== 'none' && __pepperPopoverEl.contains(ev.target));
    const isTrigger = !frameEl && __pepperIsTriggerBtn(ev.target);

    if (inPopover || isTrigger) {
      __pepperPointerDown = false;
      __pepperDragArmed = false;
      __pepperCachedDragSel = null;
      if (__pepperSelTimer) {
        clearTimeout(__pepperSelTimer);
        __pepperSelTimer = null;
      }
      return;
    }

    __pepperPointerDown = true;
    __pepperDragArmed = true;
    __pepperActiveDoc = doc;
    __pepperActiveFrame = frameEl || null;
    __pepperCachedDragSel = null;
    if (__pepperPopoverEl && __pepperPopoverEl.style.display !== 'none') {
      __pepperHidePopover();
    }
  };

  const onUp = (ev) => {
    __pepperPointerDown = false;
    recordPointer(ev);
    if (!__pepperDragArmed || doc !== __pepperActiveDoc) return;
    if (__pepperPopoverEl && __pepperPopoverEl.contains(ev.target)) return;
    if (!frameEl && __pepperIsTriggerBtn(ev.target)) return;
    const immediateSel = __pepperExtractDocSelection(doc, frameEl);
    if (immediateSel && immediateSel.text && __PEPPER_CJK_RE.test(__pepperNorm(immediateSel.text))) {
      __pepperCachedDragSel = immediateSel;
    }
    setTimeout(__pepperHandleTextSelection, 20);
    setTimeout(__pepperHandleTextSelection, 100);
  };

  win.addEventListener('mousedown', onDown, true);
  win.addEventListener('pointerdown', onDown, true);
  win.addEventListener('mouseup', onUp, true);
  win.addEventListener('pointerup', onUp, true);
  win.addEventListener('touchend', onUp, true);

  doc.addEventListener('selectionchange', () => {
    if (!__pepperDragArmed || doc !== __pepperActiveDoc) return;
    const curSel = __pepperExtractDocSelection(doc, frameEl);
    if (curSel && curSel.text && __PEPPER_CJK_RE.test(__pepperNorm(curSel.text))) {
      __pepperCachedDragSel = curSel;
    }
    if (__pepperSelTimer) clearTimeout(__pepperSelTimer);
    __pepperSelTimer = setTimeout(() => {
      if (!__pepperPointerDown && __pepperDragArmed) {
        __pepperHandleTextSelection();
      }
    }, 220);
  });

  doc.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      __pepperHidePopover();
    }
  }, true);
}

function __pepperScanIframes() {
  const iframes = document.querySelectorAll('iframe');
  for (let i = 0; i < iframes.length; i++) {
    const frame = iframes[i];
    try {
      if (frame.contentDocument && frame.contentWindow) {
        __pepperBindDocEvents(frame.contentDocument, frame.contentWindow, frame);
      }
      if (!frame.__pepperLoadHooked) {
        frame.__pepperLoadHooked = true;
        frame.addEventListener('load', () => {
          try {
            if (frame.contentDocument && frame.contentWindow) {
              __pepperBindDocEvents(frame.contentDocument, frame.contentWindow, frame);
            }
          } catch (_e) {
            // 무시
          }
        });
      }
    } catch (_err) {
      // 교차 출처 iframe 무시
    }
  }
}

// 스크립트 로드 즉시 최상위 문서 및 동적 iframe 감시 시작 (define 콜백 지연 호출 대비)
if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  __pepperBindDocEvents(document, window, null);
  __pepperScanIframes();
  if (typeof MutationObserver !== 'undefined' && document.documentElement) {
    const __pepperObs = new MutationObserver(() => {
      __pepperScanIframes();
    });
    __pepperObs.observe(document.documentElement, { childList: true, subtree: true });
  }
}

Paperdana.addons.define('pepper', (api) => {
  __pepperApi = api;
  __pepperSyncSettings();
  __pepperLoadDict();
  __pepperLoadVocab();
  __pepperBindDocEvents(document, window, null);
  __pepperScanIframes();

  // entries.reader_toolbar는 addon.json에 선언되어 코어가 도킹바 버튼을 자동 생성하고
  // 클릭 시 onLaunch({ source: 'reader_toolbar' })를 호출하므로 중복 registerToolbarItem을 호출하지 않는다.
  if (api && api.reader) {
    if (typeof api.reader.onOpen === 'function') {
      api.reader.onOpen(() => {
        __pepperLoadVocab();
        setTimeout(__pepperScanIframes, 120);
        setTimeout(__pepperScanIframes, 600);
      });
    }
    if (typeof api.reader.onClose === 'function') {
      api.reader.onClose(() => {
        __pepperHidePopover();
      });
    }
  }

  return {
    onLaunch: async (ctx) => {
      const src = (ctx && ctx.source) || '';
      const fromReader = src === 'reader_toolbar' || (!src && __pepperIsReaderOpen());
      if (fromReader) {
        __pepperToggleSearchPopover();
        return;
      }
      __pepperOpenVocabPanel();
    },

    settingsPanel: {
      // 명사형 라벨 + i 툴팁, 즉시 반영·저장 (가이드 §3.3)
      render: async (container, handle) => {
        const settings = await api.settings.get();
        const DEFAULTS = {
          auto_selection_tooltip: 'true',
          record_history: 'true',
        };
        const cur = {
          auto_selection_tooltip: settings.auto_selection_tooltip !== 'false' ? 'true' : 'false',
          record_history: settings.record_history !== 'false' ? 'true' : 'false',
        };
        __pepperSettings.auto_selection_tooltip = cur.auto_selection_tooltip;
        __pepperSettings.record_history = cur.record_history;
        const infoTip = (tip) => (tip
          ? `<span class="pd-addon-tip" tabindex="0" data-tip="${tip}" aria-label="${tip}">i</span>`
          : '');
        const switchRow = (key, title, on, tip = '') => `
          <div class="pd-addon-row">
            <div class="pd-addon-info"><span class="pd-addon-title">${title}${infoTip(tip)}</span></div>
            <button type="button" class="pd-switch ${on ? 'is-on' : ''}" role="switch"
                    aria-checked="${on}" aria-label="${title}" data-key="${key}">
              <span class="pd-switch-knob"></span>
            </button>
          </div>`;

        container.innerHTML = `
          <div class="pd-addon-settings">
            <div class="pd-addon-group">
              <div class="pd-addon-group-header"><div class="pd-addon-group-title">한자 조회</div></div>
              ${switchRow('auto_selection_tooltip', '드래그 팝업', cur.auto_selection_tooltip === 'true', 'PDF에서 한자를 드래그하면 훈·음 팝업을 띄웁니다.')}
              ${switchRow('record_history', '조회 기록', cur.record_history === 'true', "드래그해 찾은 한자를 漢字 수첩의 '최근 찾은 한자'에 남깁니다.")}
            </div>
            <div class="pd-addon-reset-row">
              <button type="button" class="btn btn-secondary btn-sm" id="btnResetSettings">기본값 복원</button>
            </div>
          </div>
        `;

        if (handle && typeof handle.setFooter === 'function') {
          handle.setFooter([
            {
              label: '닫기',
              kind: 'secondary',
              align: 'right',
              onClick: () => {
                if (typeof handle.close === 'function') handle.close();
              }
            }
          ]);
        }

        // i 툴팁: 패널(overflow)에 잘리지 않도록 화면 기준(fixed)으로 띄우고, 가장자리에서는 안쪽으로 밀어 넣음
        let tipEl = document.getElementById('pepperTipBubble');
        if (!tipEl) {
          tipEl = document.createElement('div');
          tipEl.id = 'pepperTipBubble';
          tipEl.className = 'pd-addon-tip-bubble';
          tipEl.setAttribute('role', 'tooltip');
          document.body.appendChild(tipEl);
        }
        const hideTip = () => { tipEl.classList.remove('is-on'); };
        const showTip = (el) => {
          tipEl.textContent = el.dataset.tip || '';
          tipEl.classList.add('is-on');
          const r = el.getBoundingClientRect();
          const w = tipEl.offsetWidth;
          const h = tipEl.offsetHeight;
          const vw = document.documentElement.clientWidth || window.innerWidth;
          const gap = 8;
          const left = Math.max(gap, Math.min(r.left + r.width / 2 - w / 2, vw - w - gap));
          const above = r.top - h - 6 >= gap;
          tipEl.style.left = `${left}px`;
          tipEl.style.top = `${above ? r.top - h - 6 : r.bottom + 6}px`;
        };
        container.querySelectorAll('.pd-addon-tip').forEach((el) => {
          el.addEventListener('mouseenter', () => showTip(el));
          el.addEventListener('focus', () => showTip(el));
          el.addEventListener('mouseleave', hideTip);
          el.addEventListener('blur', hideTip);
        });
        container.addEventListener('scroll', hideTip, true);

        let isResetting = false;
        const paintSwitch = (btn, on) => {
          btn.classList.toggle('is-on', on);
          btn.setAttribute('aria-checked', String(on));
        };

        const syncPopSwitch = () => {
          const popSw = document.getElementById('pepperPopDragSwitch');
          if (popSw) {
            const on = __pepperSettings.auto_selection_tooltip !== 'false';
            popSw.classList.toggle('is-on', on);
            popSw.setAttribute('aria-checked', String(on));
          }
          __pepperNotifyVocabPainters();
        };

        // 스위치: 누르는 즉시 반영·저장, 실패하면 되돌림
        container.querySelectorAll('.pd-switch[data-key]').forEach((btn) => {
          btn.addEventListener('click', async () => {
            if (btn.classList.contains('is-pending') || isResetting) return;
            btn.classList.add('is-pending');
            const key = btn.dataset.key;
            const nextVal = !btn.classList.contains('is-on');
            paintSwitch(btn, nextVal);
            try {
              await api.settings.set({ [key]: String(nextVal) });
              __pepperSettings[key] = String(nextVal);
              syncPopSwitch();
            } catch (err) {
              paintSwitch(btn, !nextVal);
              api.toast(`저장 실패: ${err.message}`, 'error');
            } finally {
              btn.classList.remove('is-pending');
            }
          });
        });

        // 기본값 복원: 진행 중 입력을 막고 화면을 먼저 맞춘 뒤 한 번에 저장
        const resetBtn = container.querySelector('#btnResetSettings');
        resetBtn.addEventListener('click', async () => {
          if (isResetting) return;
          isResetting = true;
          resetBtn.disabled = true;
          const before = { ...__pepperSettings };
          container.querySelectorAll('.pd-switch[data-key]').forEach((sw) => paintSwitch(sw, DEFAULTS[sw.dataset.key] === 'true'));
          Object.assign(__pepperSettings, DEFAULTS);
          syncPopSwitch();
          try {
            await api.settings.set(DEFAULTS);
          } catch (err) {
            Object.assign(__pepperSettings, before);
            syncPopSwitch();
            api.toast(`저장 실패: ${err.message}`, 'error');
          } finally {
            isResetting = false;
            resetBtn.disabled = false;
          }
        });
      }
    }
  };
});
