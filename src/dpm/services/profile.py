"""내 프로필 유스케이스 — 조회·저장(변경 이력 기록)·내 주소 판별.

저장한 프로필이 없으면 설정 파일 `[me]` 로 만든 초기값(`seed`)을 돌려준다.
한 번 저장하면 DB 값이 원본이고 설정 파일 `[me]` 는 더 이상 쓰지 않는다 (ADR 0006).
"""

from __future__ import annotations

from dpm.domain.audit import AuditAction
from dpm.domain.profile import Profile, ProfileDraft
from dpm.ports.clock import Clock
from dpm.ports.uow import UnitOfWorkFactory
from dpm.services.audit import record_change


class ProfileService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, *, seed: Profile) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._seed = seed

    def get(self) -> Profile:
        with self._uow_factory() as uow:
            return uow.profile.get() or self._seed

    def is_mine(self, address: str) -> bool:
        """메일 주소가 내 주소(별칭 포함)인지 — 2단계 메일 수집에서 받은·보낸 구분에 쓴다."""
        return self.get().is_mine(address)

    def save(self, draft: ProfileDraft) -> Profile:
        now = self._clock.now()
        with self._uow_factory() as uow:
            stored = uow.profile.get()
            before = stored or self._seed
            after = draft.apply(before, now=now)
            if stored is not None and after.audit_fields() == stored.audit_fields():
                return stored  # 바뀐 것 없음
            uow.profile.save(after)
            if stored is None:  # 처음 저장 — 초기값이 아니라 저장한 값 전체를 남긴다
                record_change(uow.audit, AuditAction.CREATED, after=after, at=now)
            else:
                record_change(uow.audit, AuditAction.UPDATED, before=stored, after=after, at=now)
            uow.commit()
        return after
