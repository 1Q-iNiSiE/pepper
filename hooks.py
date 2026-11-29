"""
Paperdana 한자 옥편 & 사전 애드온 생명주기 훅 및 상태 보고 모듈.
"""

from typing import Any, Dict
from backend.addons.sdk import Sdk


def on_install(sdk: Sdk) -> None:
    """애드온 최초 설치 시 기본 설정값을 초기화합니다."""
    if not sdk.settings.get("auto_selection_tooltip"):
        sdk.settings.set("auto_selection_tooltip", "true")
    if not sdk.settings.get("record_history"):
        sdk.settings.set("record_history", "true")


def on_enable(sdk: Sdk) -> None:
    """애드온 활성화 시 호출됩니다."""
    pass


def on_disable(sdk: Sdk) -> None:
    """애드온 비활성화 시 호출됩니다."""
    pass


def on_uninstall(sdk: Sdk, delete_library_data: bool = False) -> None:
    """애드온 삭제 시 호출됩니다. delete_library_data가 True면 단어장 데이터를 정리합니다."""
    if delete_library_data:
        # 단어장·조회 기록: 서재 데이터 폴더의 파일과, 폴더를 쓸 수 없을 때 쓰는 설정 저장소 양쪽 정리
        # (공식 API sdk.library_dir()/data를 먼저 → router._library_data_dir와 같은 순서)
        from pathlib import Path
        data_dir = None
        for getter in (lambda: Path(sdk.library_dir(create=False)) / "data", lambda: sdk.library_data_dir(create=False)):
            try:
                data_dir = Path(getter())
                break
            except Exception:  # noqa: BLE001
                continue
        for name in ("vocab", "history"):
            if data_dir is not None:
                f = data_dir / f"{name}.json"
                if f.is_file():
                    f.unlink(missing_ok=True)
            try:
                sdk.settings.set(f"_store_{name}", "")
            except Exception:  # noqa: BLE001
                pass


def status(sdk: Sdk) -> Dict[str, Any]:
    """애드온 카드 상태. 설정이 필요 없고 외부 연결에 의존하지 않으므로 항상 정상이며, 문구는 비워 둔다."""
    return {"state": "ready"}
