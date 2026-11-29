"""코어 앱 없이 router.py / hooks.py를 불러오기 위한 가짜 backend.addons.sdk 모듈.

stubs/backend/addons/sdk.py는 타입 힌트용이라 실제로 동작하지 않으므로,
테스트에 필요한 최소 동작(라우트 데코레이터, 설정 저장소, 서재 데이터 폴더)만 흉내 냅니다.
fastapi가 설치되어 있지 않아도 테스트가 돌도록 fastapi.Request도 가짜로 채웁니다.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class FakeRouter:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], tuple[object, object]] = {}

    def _deco(self, method: str, path: str, level: object):
        def wrap(fn):
            self.routes[(method, path)] = (fn, level)
            return fn
        return wrap

    def get(self, path, *, level=2, **_kw):
        return self._deco("GET", path, level)

    def post(self, path, *, level=2, **_kw):
        return self._deco("POST", path, level)

    def delete(self, path, *, level=2, **_kw):
        return self._deco("DELETE", path, level)


class FakeSettings:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str, default: str = "") -> str:
        return self.data.get(key, default)

    def set(self, key: str, value: str) -> None:
        self.data[key] = value


class FakeSdk:
    def __init__(self, addon_id: str) -> None:
        self.id = addon_id
        self.settings = FakeSettings()
        self._data_dir = Path(tempfile.mkdtemp(prefix="pepper_test_")) / "data"
        self._data_dir.mkdir()
        self._router = FakeRouter()

    def router(self) -> FakeRouter:
        return self._router

    def library_dir(self, create: bool = True) -> Path:
        """실제 코어 규격: <서재>/addons/<id>/ (코어 팀 확인, 2026-11)"""
        return self._data_dir.parent

    def library_data_dir(self, create: bool = True) -> Path:
        """가이드 §4에 적혀 있던 이름. 코어에 별칭으로 추가 예정 - 여기서는 library_dir()/data와 같은 곳"""
        return self._data_dir


def install() -> None:
    sdk_mod = types.ModuleType("backend.addons.sdk")
    sdk_mod.Sdk = FakeSdk
    sys.modules.setdefault("backend", types.ModuleType("backend"))
    sys.modules.setdefault("backend.addons", types.ModuleType("backend.addons"))
    sys.modules["backend.addons.sdk"] = sdk_mod
    try:
        import fastapi  # noqa: F401
    except ImportError:
        fa = types.ModuleType("fastapi")
        fa.Request = object

        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                super().__init__(detail)
                self.status_code, self.detail = status_code, detail

        fa.HTTPException = HTTPException
        sys.modules["fastapi"] = fa


def load(module_name: str):
    install()
    spec = importlib.util.spec_from_file_location(f"pepper_{module_name}", ROOT / f"{module_name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
