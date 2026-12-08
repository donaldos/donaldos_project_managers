"""프로젝트 특성 프로필 — 2단계 규칙 분류의 입력.

종류 5가지: 고객 도메인, 핵심 키워드, 제목 패턴(정규식), 제외어, 관련 폴더.
가중치는 항목마다 두지 않는다. 신호 종류별 가중치는 2단계 분류 설정에서 정한다.

일치 규칙(2단계에서 그대로 쓴다)
- 키워드·제외어: 대소문자 무시. 영문·숫자로 시작/끝나는 키워드는 영문 단어 안에서 걸리지 않는다
  ('LIG' 는 'daylight' 에 안 걸림). 한글은 붙어 있어도 걸린다 ('세라젬에서' 는 '세라젬' 에 걸림)
- 도메인: 주소의 도메인이 같거나 그 하위 도메인 (mail.kwater.or.kr → kwater.or.kr)
- 제목 패턴: 대소문자 무시 정규식 search
- 폴더: 대소문자 무시, 같거나 그 하위 폴더 ('고객A' → '고객A/2026')

변경 이력은 프로젝트 단위 한 건: entity="project_traits", entity_id=프로젝트 id,
diff 는 `{종류: [이전 목록, 이후 목록]}`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import ClassVar

from dpm.domain.audit import JsonValue
from dpm.domain.errors import InvalidInputError
from dpm.domain.organizations import normalize_domain

VALUE_MAX = 200
KEYWORD_MIN = 2
PER_KIND_MAX = 50


class TraitKind(StrEnum):
    DOMAIN = "domain"
    KEYWORD = "keyword"
    SUBJECT = "subject"
    EXCLUDE = "exclude"
    FOLDER = "folder"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def hint(self) -> str:
        return _HINTS[self]

    @property
    def splits_on_comma(self) -> bool:
        """쉼표로 여러 값을 넣을 수 있는 종류 (정규식·폴더는 쉼표가 값에 들어갈 수 있어 제외)."""
        return self in (TraitKind.DOMAIN, TraitKind.KEYWORD, TraitKind.EXCLUDE)


_LABELS = {
    TraitKind.DOMAIN: "고객 도메인",
    TraitKind.KEYWORD: "핵심 키워드",
    TraitKind.SUBJECT: "제목 패턴",
    TraitKind.EXCLUDE: "제외어",
    TraitKind.FOLDER: "관련 폴더",
}

_HINTS = {
    TraitKind.DOMAIN: "메일 주소의 @ 뒤. 예: kwater.or.kr — 하위 도메인도 포함 (www. 는 뗀다)",
    TraitKind.KEYWORD: "제목·요약에 있으면 이 프로젝트 쪽으로",
    TraitKind.SUBJECT: r"정규식, 대소문자 무시. 예: \[ABC\]|ABC-\d+",
    TraitKind.EXCLUDE: "있으면 이 프로젝트에서 뺀다",
    TraitKind.FOLDER: "메일 폴더 이름. 예: INBOX/고객A — 하위 폴더 포함",
}


def parse_kind(raw: str) -> TraitKind:
    try:
        return TraitKind(raw.strip())
    except ValueError:
        raise InvalidInputError({"kind": "종류를 목록에서 고르세요"}) from None


def parse_values(kind: TraitKind, raw: str) -> list[str]:
    """화면 입력 → 정규화된 값 목록 (입력 순서, 중복 제거). 틀리면 InvalidInputError."""
    pieces = re.split(r"[,\n]" if kind.splits_on_comma else r"\n", raw)
    values: list[str] = []
    for piece in pieces:
        if not piece.strip():
            continue
        try:
            value = normalize_value(kind, piece)
        except ValueError as exc:
            raise InvalidInputError({"value": str(exc)}) from None
        if value.lower() not in (v.lower() for v in values):
            values.append(value)
    if not values:
        raise InvalidInputError({"value": "값을 입력하세요"})
    return values


def normalize_value(kind: TraitKind, raw: str) -> str:
    """값 하나를 정규화한다. 형식이 틀리면 ValueError(화면에 보일 문장)."""
    if kind is TraitKind.DOMAIN:
        return normalize_domain(raw)
    if kind is TraitKind.SUBJECT:
        value = raw.strip()
        _check_length(value)
        try:
            pattern = re.compile(value, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"정규식 오류: {exc.msg} — {value}") from None
        if pattern.search(""):
            raise ValueError(f"빈 제목에도 걸리는 패턴은 쓸 수 없습니다: {value}")
        return value
    if kind is TraitKind.FOLDER:
        value = raw.strip().replace("\\", "/").strip("/")
        _check_length(value)
        return value
    value = " ".join(raw.split())  # 키워드·제외어
    _check_length(value)
    if len(value) < KEYWORD_MIN:
        raise ValueError(f"{KEYWORD_MIN}자 이상으로 입력하세요: {value}")
    return value


def _check_length(value: str) -> None:
    if not value:
        raise ValueError("값을 입력하세요")
    if len(value) > VALUE_MAX:
        raise ValueError(f"{VALUE_MAX}자 이하로 입력하세요")


# ------------------------------------------------------------------ 일치 규칙


def keyword_hits(keyword: str, text: str) -> bool:
    """키워드가 글에 있는지 (대소문자 무시, 영문·숫자 경계 지킴)."""
    word = keyword.strip().lower()
    if not word:
        return False
    head = r"(?<![a-z0-9])" if re.match(r"[a-z0-9]", word) else ""
    tail = r"(?![a-z0-9])" if re.search(r"[a-z0-9]$", word) else ""
    if not head and not tail:
        return word in text.lower()
    return re.search(head + re.escape(word) + tail, text.lower()) is not None


def domain_hits(domain: str, address: str) -> bool:
    """메일 주소(또는 도메인)가 그 도메인이거나 하위 도메인인지."""
    host = address.strip().lower().rsplit("@", 1)[-1].rstrip(".>")
    d = domain.lower()
    if d.startswith("www.") and "." in d[4:]:  # 예전에 웹사이트 주소로 저장된 값
        d = d[4:]
    return host == d or host.endswith("." + d)


def subject_hits(pattern: str, subject: str) -> bool:
    """잘못된 정규식(저장된 뒤 규칙이 바뀐 경우 등)은 일치하지 않는 것으로 본다."""
    try:
        return re.search(pattern, subject, re.IGNORECASE) is not None
    except re.error:
        return False


def folder_hits(folder: str, mailbox: str) -> bool:
    f = folder.lower().strip("/")
    m = mailbox.replace("\\", "/").lower().strip("/")
    return m == f or m.startswith(f + "/")


# ------------------------------------------------------------------ 엔티티


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectTrait:
    project_id: str
    kind: TraitKind
    value: str
    added_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectTraits:
    """프로젝트 하나의 특성 전체 (이력 단위)."""

    AUDIT_ENTITY: ClassVar[str] = "project_traits"

    project_id: str
    items: tuple[ProjectTrait, ...] = ()

    @property
    def id(self) -> str:
        return self.project_id

    def values(self, kind: TraitKind) -> list[str]:
        """추가한 순."""
        return [t.value for t in self.items if t.kind is kind]

    def has(self, kind: TraitKind, value: str) -> bool:
        return value.lower() in (v.lower() for v in self.values(kind))

    @property
    def empty(self) -> bool:
        return not self.items

    def audit_fields(self) -> dict[str, JsonValue]:
        return {k.value: list[JsonValue](self.values(k)) for k in TraitKind}
