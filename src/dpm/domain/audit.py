"""변경 이력."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """엔티티 하나에 대한 변경 한 건. `diff` 예: {"status": ["진행", "종료"]}."""

    entity: str
    entity_id: str
    action: str
    at: datetime
    diff: Mapping[str, Any] = field(default_factory=dict)
    id: int | None = None
