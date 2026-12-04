"""내 프로필 Sql 리포지토리 — `app_meta` 의 'profile' 키에 JSON 한 건으로 저장한다.

한 건뿐이고 검색할 일이 없어 별도 테이블을 두지 않는다 (스키마 변경 없음).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from dpm.adapters.db.models import AppMetaRow
from dpm.domain.profile import Profile

PROFILE_KEY = "profile"


class SqlProfileRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self) -> Profile | None:
        row = self._s.get(AppMetaRow, PROFILE_KEY)
        if row is None:
            return None
        data: dict[str, Any] = json.loads(row.value)
        return Profile(
            name=str(data.get("name", "")),
            emails=tuple(str(e) for e in data.get("emails", [])),
            signature=str(data.get("signature", "")),
            updated_at=datetime.fromisoformat(data["updated_at"]),
        )

    def save(self, profile: Profile) -> None:
        if profile.updated_at is None:
            raise ValueError("저장 시각(updated_at)이 없는 프로필은 저장할 수 없습니다")
        value = json.dumps(
            {
                "name": profile.name,
                "emails": list(profile.emails),
                "signature": profile.signature,
                "updated_at": profile.updated_at.isoformat(),
            },
            ensure_ascii=False,
        )
        self._s.merge(AppMetaRow(key=PROFILE_KEY, value=value))
        self._s.flush()
