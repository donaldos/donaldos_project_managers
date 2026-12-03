"""로그 설정. `extra={...}` 로 넘긴 구조화 필드를 메시지 뒤에 key=value 로 붙인다."""

from __future__ import annotations

import logging

_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({})).keys()) | {
    "message",
    "asctime",
    "color_message",  # uvicorn 이 넣는 터미널 색상용 사본
}


class KeyValueFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS}
        if not extras:
            return base
        fields = " ".join(f"{k}={v!r}" for k, v in sorted(extras.items()))
        return f"{base} | {fields}"


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(KeyValueFormatter("%(asctime)s %(levelname)-5s [%(name)s] %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
