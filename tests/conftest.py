"""모든 테스트 공용 설정."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_dpm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """개발자 PC 의 DPM_* 환경변수(DPM_CONFIG 등)가 테스트에 섞이지 않게 지운다."""
    for key in list(os.environ):
        if key.startswith("DPM_"):
            monkeypatch.delenv(key)
