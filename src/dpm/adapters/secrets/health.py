"""keyring 점검."""

from __future__ import annotations

import keyring
from keyring.backends import fail
from keyring.errors import KeyringError

from dpm.adapters.secrets.keyring_store import DEFAULT_SERVICE
from dpm.domain.health import CheckResult, CheckStatus

_PROBE_NAME = "__dpm_doctor_probe__"  # 읽기만 한다 — 저장하지 않음


class KeyringCheck:
    name = "keyring"

    def run(self) -> CheckResult:
        backend = keyring.get_keyring()
        backend_name = f"{type(backend).__module__}.{type(backend).__name__}"
        if isinstance(backend, fail.Keyring):
            return CheckResult(
                self.name,
                CheckStatus.FAIL,
                "사용할 수 있는 비밀값 저장소가 없음",
                "Windows 에서 실행하거나 OS 키체인(Secret Service 등)을 설치",
            )
        try:
            keyring.get_password(DEFAULT_SERVICE, _PROBE_NAME)
        except KeyringError as exc:
            return CheckResult(
                self.name, CheckStatus.FAIL, f"{backend_name} 읽기 실패 ({type(exc).__name__})"
            )
        return CheckResult(self.name, CheckStatus.OK, backend_name)
