"""내 프로필 — 이름, 내 메일 주소들(별칭 포함), 서명.

내 주소 목록은 2단계에서 "내가 보낸 메일·내 회신" 을 가려내는 데 쓴다 (`is_mine`).
원본은 DB 다. 설정 파일 `[me]` 는 화면에서 한 번도 저장하지 않았을 때의 초기값일 뿐이다 (ADR 0006).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.contacts import normalize_email
from dpm.domain.errors import InvalidInputError

NAME_MAX = 100
SIGNATURE_MAX = 2000
EMAILS_MAX = 20


@dataclass(frozen=True, slots=True, kw_only=True)
class Profile:
    AUDIT_ENTITY: ClassVar[str] = "profile"
    ID: ClassVar[str] = "me"

    name: str = ""
    emails: tuple[str, ...] = ()
    signature: str = ""
    updated_at: datetime | None = None  # None = 아직 저장한 적 없음 (설정 파일 초기값)

    @property
    def id(self) -> str:
        return self.ID

    @property
    def saved(self) -> bool:
        return self.updated_at is not None

    @classmethod
    def seed(cls, name: str, emails: list[str] | tuple[str, ...]) -> Profile:
        """설정 파일 `[me]` → 저장 전 초기값. 형식이 틀린 주소는 조용히 뺀다."""
        good: list[str] = []
        for raw in emails:
            try:
                email = normalize_email(raw)
            except ValueError:
                continue
            if email not in good:
                good.append(email)
        return cls(name=" ".join(name.split())[:NAME_MAX], emails=tuple(good))

    def is_mine(self, address: str) -> bool:
        """메일 주소가 내 주소(별칭 포함)인지. 대소문자·<> 무시, 형식이 틀리면 False."""
        try:
            return normalize_email(address) in self.emails
        except ValueError:
            return False

    def audit_fields(self) -> dict[str, JsonValue]:
        return {"name": self.name, "emails": list(self.emails), "signature": self.signature}


@dataclass(frozen=True, slots=True)
class ProfileDraft:
    """화면 입력 그대로. emails 는 줄바꿈·쉼표·세미콜론·공백으로 구분."""

    name: str = ""
    emails: str = ""
    signature: str = ""

    @classmethod
    def of(cls, profile: Profile) -> ProfileDraft:
        return cls(name=profile.name, emails="\n".join(profile.emails), signature=profile.signature)

    def apply(self, current: Profile, *, now: datetime) -> Profile:
        """검증해서 새 프로필을 만든다. 서명은 줄바꿈을 지키고 줄 끝 공백만 정리한다."""
        errors: dict[str, str] = {}

        name = " ".join(self.name.split())
        if not name:
            errors["name"] = "이름을 입력하세요"
        elif len(name) > NAME_MAX:
            errors["name"] = f"이름은 {NAME_MAX}자 이하로 입력하세요"

        emails: list[str] = []
        bad: list[str] = []
        for token in re.split(r"[\s,;]+", self.emails):
            if not token:
                continue
            try:
                email = normalize_email(token)
            except ValueError:
                bad.append(token)
                continue
            if email not in emails:
                emails.append(email)
        if bad:
            errors["emails"] = f"이메일 형식이 아닙니다: {', '.join(bad)}"
        elif not emails:
            errors["emails"] = "내 메일 주소를 하나 이상 입력하세요 (내 회신 감지에 씁니다)"
        elif len(emails) > EMAILS_MAX:
            errors["emails"] = f"주소는 {EMAILS_MAX}개까지 등록할 수 있습니다"

        lines = [line.rstrip() for line in self.signature.replace("\r\n", "\n").split("\n")]
        signature = "\n".join(lines).strip("\n")
        if len(signature) > SIGNATURE_MAX:
            errors["signature"] = f"서명은 {SIGNATURE_MAX}자 이하로 입력하세요"

        if errors:
            raise InvalidInputError(errors)
        return replace(
            current, name=name, emails=tuple(emails), signature=signature, updated_at=now
        )
