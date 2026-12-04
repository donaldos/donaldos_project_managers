"""파일 이름 시각 — 저장은 UTC, 파일 이름은 현지 시각."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from dpm.core.clock import file_stamp

KST = timezone(timedelta(hours=9))
AT = datetime(2026, 12, 3, 15, 30, 5, tzinfo=UTC)


def test_현지_시각으로_바꿔_적는다() -> None:
    assert file_stamp(AT, tz=KST) == "20261204-003005"  # 날짜도 넘어간다
    assert file_stamp(AT, tz=UTC) == "20261203-153005"


def test_초를_뺄_수_있다() -> None:
    assert file_stamp(AT, tz=KST, seconds=False) == "20261204-0030"


def test_tz_를_안_주면_이_PC_의_시간대() -> None:
    assert file_stamp(AT) == AT.astimezone().strftime("%Y%m%d-%H%M%S")
