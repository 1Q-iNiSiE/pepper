# 개발 메모 (배포 ZIP에는 들어가지 않음)

| 작업 | 명령 |
|---|---|
| 테스트 | `python -m unittest discover -s tests` |
| 버전 올리기 | `python tools/bump_version.py <주.부.수>` (addon.json·main.js 갱신). 마이너가 바뀌면 `CHANGELOG.md`에 `## 주.부.수` 항목 추가 |
| 확장 사전 다시 만들기 | `python tools/build_dict.py` (실제로 내려받아 다시 만듦) |
| 빌드 | `python package.py` → `dist/pepper-<버전>.zip` |

- 직접 고치는 사전 원본은 `data/hanja_db.json`, `data/hanja_ext.sqlite3`는 `build_dict.py`가 만드는 생성물입니다. `static/main.js`에 사전 데이터를 직접 넣지 마세요.
- 버전 원본은 `addon.json`이고 `tests/test_consistency.py`가 어긋남을 잡습니다.
- 백엔드(`router.py`)가 바뀐 업데이트는 앱을 완전히 재시작해야 반영됩니다.
- 사전 데이터 출처·라이선스(libhangul BSD, Unicode Unihan)는 `LICENSE`에 있습니다.
- 릴리스 운용: `CHANGELOG.md`는 이 `-dev` 저장소에서만 고치고 `tools/sync_public.py`로 공개본에 그대로 복사합니다(공개본 직접 수정 금지 - 다음 동기화에 덮어써짐). GitHub Releases 본문에는 해당 버전 요약만 짧게 적고 배포 ZIP을 첨부하며, 태그는 push하지 않습니다(과거 `dist/` ZIP 유출 방지).
