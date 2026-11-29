"""
Paperdana Add-on Backend SDK Stub
IDE(VS Code, PyCharm 등)에서 타입 힌트와 코드 자동완성(IntelliSense)을 제공하기 위한 스텁 모듈입니다.
외부 개발 환경에서 코어 앱 전체가 없어도 타입 검사와 필드 힌트를 온전히 활용할 수 있습니다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypedDict
from fastapi import APIRouter


class PaperData(TypedDict, total=False):
    """
    Paperdana 논문 레코드 데이터 명세 (sdk.papers.get(id) 반환 타입)
    """
    id: int                     # 논문 고유 ID (PK)
    uid: str                    # 고유 식별자 문자열
    title: str                  # 논문 제목
    subtitle: str               # 부제목
    authors: str                # 저자명 문자열 (예: 'Vaswani, A. and Shazeer, N.') - 주의: 'author'가 아닌 'authors' (복수형)
    year: str                   # 출판/발행 연도 (문자열 또는 숫자)
    month: str                  # 출판 월
    journal: str                # 학술지/저널명
    volume: str                 # 권(Volume)
    issue: str                  # 호(Issue)
    pages: str                  # 페이지 범위 (예: '100-115')
    publisher: str              # 출판사
    doc_type: str               # 문서 유형
    doi: str                    # DOI 식별자 (예: '10.1145/...')
    url: str                    # 원문 웹 링크 URL
    issn: str                   # ISSN
    isbn: str                   # ISBN
    abstract: str               # 논문 초록
    keywords: str               # 키워드
    filename: str               # PDF 파일명 (예: 'attention.pdf')
    filepath: str               # 서재 내 절대 파일 경로
    file_size: int              # 파일 용량(바이트)
    page_count: int             # 총 페이지 수
    is_starred: int             # 별표 여부 (0 또는 1)
    is_favorite: int            # 즐겨찾기 여부 (0 또는 1)
    notes: str                  # 사용자 메모
    extra_meta: str             # 추가 메타데이터 JSON 문자열


class AddonRouter(APIRouter):
    """
    애드온 전용 백엔드 라우터 (주소: /api/x/<addon_id>/...)
    모든 라우트 데코레이터에 인가 등급(`level`)을 필수로 선언해야 합니다.
    - level=1: 누구나 접근 가능한 공개 API
    - level=2: 일반 조회/UI 연동 API (원격 접속 시 비밀번호 보호 모드 적용)
    - level="3a": 서재 내 데이터 변경/파일 생성 API
    - level="3b": 시스템 관리/설정 변경 API
    """
    def get(self, path: str, *, level: int | str = 2, **kwargs: Any) -> Callable[..., Any]: ...
    def post(self, path: str, *, level: int | str = 2, **kwargs: Any) -> Callable[..., Any]: ...
    def put(self, path: str, *, level: int | str = 2, **kwargs: Any) -> Callable[..., Any]: ...
    def delete(self, path: str, *, level: int | str = 2, **kwargs: Any) -> Callable[..., Any]: ...


class _Settings:
    """애드온 전용 영속 설정 관리자"""
    def get(self, key: str, default: str = "") -> str: ...
    def set(self, key: str, value: str) -> None: ...
    def delete(self, key: str) -> None: ...


class _Papers:
    """논문 조회 및 PDF 안전 조작 모듈"""
    def get(self, paper_id: int) -> Optional[PaperData]:
        """논문 메타데이터 사본을 반환합니다. 존재하지 않으면 None."""
        ...

    def pdf_path(self, paper_id: int) -> Optional[Path]:
        """논문 PDF 파일 경로를 반환합니다."""
        ...

    def original_path(self, paper_id: int) -> Optional[Path]:
        """최초 원본 PDF 보관 경로를 반환합니다."""
        ...

    def has_original(self, paper_id: int) -> bool:
        """최초 원본이 보관되어 있는지 확인합니다."""
        ...

    def replace_pdf(self, paper_id: int, new_file: Path, keep_original: bool = True) -> Dict[str, Any]:
        """논문 PDF를 교체합니다 (원본 보관 및 DB/색인 자동 갱신)."""
        ...

    def restore_original(self, paper_id: int) -> Dict[str, Any]:
        """보관된 최초 원본 PDF로 복원합니다."""
        ...


class _Index:
    """전체 텍스트 색인 제어 모듈"""
    def request(self, paper_ids: List[int]) -> None:
        """논문 본문 검색 색인 갱신을 요청합니다."""
        ...


class _Jobs:
    """애드온 백그라운드 작업 관리자"""
    def get(self, job_id: str) -> Optional[Dict[str, Any]]: ...
    def running(self) -> Optional[Dict[str, Any]]: ...
    def latest(self, **meta: Any) -> Optional[Dict[str, Any]]: ...
    def start(self, name: str, fn: Callable[..., Any], **meta: Any) -> str: ...


class Sdk:
    """
    Paperdana 추가 기능 서버 통로 (SDK)
    애드온 백엔드 코드가 본체 기능과 통신하는 공식 안정 통로입니다.
    """
    def __init__(self, addon_id: str) -> None:
        self.id = addon_id
        self.settings = _Settings()
        self.papers = _Papers()
        self.index = _Index()
        self.jobs = _Jobs()

    def router(self) -> AddonRouter:
        """애드온 전용 FastAPI APIRouter 객체를 생성합니다."""
        ...

    def pc_dir(self, create: bool = True) -> Path:
        """이 PC 로컬 전용 애드온 디렉터리 (host_config/addons/<id>/)를 반환합니다."""
        ...

    def library_dir(self, create: bool = True) -> Path:
        """현재 서재 내 애드온 전용 디렉터리 경로 (<서재>/addons/<id>/)를 반환합니다."""
        ...

    def library_data_dir(self, create: bool = True) -> Path:
        """[주의] 코어 v0.10.115 이하에는 없음 (가이드 §4의 오기, 코어 팀 확인 2026-11). 별칭으로 추가 예정.
        실제로는 library_dir()를 쓰십시오."""
        ...
