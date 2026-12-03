"""파일 시스템·네트워크 관련 점검과 도구."""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path

from dpm.core.config import load_settings
from dpm.core.errors import ConfigError, ConfigNotFoundError
from dpm.domain.health import CheckResult, CheckStatus


class ConfigCheck:
    name = "설정 파일"

    def __init__(self, path: Path) -> None:
        self._path = path

    def run(self) -> CheckResult:
        try:
            load_settings(self._path)
        except ConfigNotFoundError:
            return CheckResult(self.name, CheckStatus.FAIL, f"없음: {self._path}", "dpm init")
        except ConfigError as exc:
            first_lines = " / ".join(str(exc).splitlines()[1:4])
            return CheckResult(
                self.name, CheckStatus.FAIL, f"{self._path} — {first_lines}", "설정 파일 수정"
            )
        return CheckResult(self.name, CheckStatus.OK, str(self._path))


class WritableDirCheck:
    """폴더가 있고(없으면 만들 수 있고) 쓸 수 있는지. 확인용 임시 파일은 바로 지운다."""

    def __init__(self, name: str, path: Path) -> None:
        self.name = name
        self._path = path

    def run(self) -> CheckResult:
        path = self._path
        try:
            existing = path if path.exists() else _nearest_existing_parent(path)
            with tempfile.NamedTemporaryFile(dir=existing, prefix=".dpm-write-test-"):
                pass
        except OSError as exc:
            return CheckResult(self.name, CheckStatus.FAIL, f"쓸 수 없음: {path} ({exc.strerror})")
        if not path.exists():
            return CheckResult(self.name, CheckStatus.OK, f"{path} (처음 사용할 때 생성)")
        return CheckResult(self.name, CheckStatus.OK, str(path))


def _nearest_existing_parent(path: Path) -> Path:
    for parent in path.parents:
        if parent.exists():
            return parent
    return Path.cwd()


def port_in_use(host: str, port: int, *, timeout: float = 0.3) -> bool:
    """해당 주소에 이미 무언가 연결을 받고 있는지."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0
