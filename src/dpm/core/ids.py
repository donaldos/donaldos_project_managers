"""엔티티 내부 ID — UUID4 문자열. 화면에 보이는 코드와 분리해 연결이 깨지지 않게 한다."""

from __future__ import annotations

import uuid
from collections.abc import Callable

IdFactory = Callable[[], str]


def new_id() -> str:
    return str(uuid.uuid4())
