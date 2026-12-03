"""웹 앱 수명 — 서버 시작·종료에 맞춰 스케줄러 등을 켜고 끈다."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dpm.bootstrap import Container
from dpm.core.config import PathsConfig, Settings
from dpm.web.app import create_app
from tests.fakes.clock import FixedClock

BASE_URL = "http://127.0.0.1:8765"


class Recorder:
    def __init__(self, name: str, log: list[str], *, fail_start: bool = False) -> None:
        self.name = name
        self.log = log
        self.fail_start = fail_start

    def start(self) -> None:
        if self.fail_start:
            raise RuntimeError(f"{self.name} 시작 실패")
        self.log.append(f"start {self.name}")

    def stop(self) -> None:
        self.log.append(f"stop {self.name}")


class FakeServices:
    def settings(self) -> Settings:
        return Settings()


def test_구성_요소를_순서대로_켜고_거꾸로_끈다() -> None:
    log: list[str] = []
    app = create_app(FakeServices(), lifecycle=[Recorder("a", log), Recorder("b", log)])

    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get("/healthz").status_code == 200
        assert log == ["start a", "start b"]

    assert log == ["start a", "start b", "stop b", "stop a"]


def test_시작이_실패하면_이미_켠_것만_끈다() -> None:
    log: list[str] = []
    app = create_app(
        FakeServices(), lifecycle=[Recorder("a", log), Recorder("b", log, fail_start=True)]
    )

    with pytest.raises(RuntimeError, match="b 시작 실패"), TestClient(app, base_url=BASE_URL):
        pass

    assert log == ["start a", "stop a"]


def test_서버_앱은_시작할_때_DB를_준비하고_종료할_때_닫는다(tmp_path: Path) -> None:
    settings = Settings(paths=PathsConfig(data_dir=tmp_path / "data"))
    container = Container(settings=settings, clock=FixedClock())
    app = container.web_app(background=True)

    assert not settings.db_path.exists()
    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get("/healthz").status_code == 200
        assert settings.db_path.is_file()  # 스케줄러 시작 → job_runs 정리 → 마이그레이션

    assert container._engine is None
