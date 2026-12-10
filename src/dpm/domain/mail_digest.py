"""받은 메일 AI 정리 (ADR 0014) — 요약·요청사항·대응방안·할 일 후보·유의 사항.

- 무엇을 보내나: 제목·보낸/받는 사람·날짜·첨부 이름, `send_body` 가 켜져 있으면 본문.
  본문은 인용된 이전 메일과 나눠서(domain/mail_body.py) 새로 쓴 부분을 정리 대상으로,
  인용은 참고로 보낸다.
- 입력 해시 = 보낸 글 + 모델 + 프롬프트 버전. 같으면 다시 부르지 않는다.
- 응답은 구조화 출력(JSON 스키마)으로 받고, 여기서 한 번 더 검사한다 (길이 제한·기한 형식).
- 결과는 보여 주기만 한다. 할 일 후보는 제안함으로 가고(domain/suggestions.py, ADR 0015),
  Todo 는 사람이 승인할 때 만든다 (원칙 2).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, tzinfo
from enum import StrEnum
from typing import Any

from dpm.domain.errors import DomainError
from dpm.domain.mail import Address
from dpm.domain.mail_body import split_body
from dpm.domain.mail_store import Mail

FEATURE = "mail_digest"
PROMPT_VERSION = "1"
BODY_MAX_CHARS = 12_000  # 새로 쓴 본문
QUOTE_MAX_CHARS = 4_000  # 인용된 이전 메일 (참고용)
TEXT_MAX = 1_000  # 정리 결과 한 항목
LIST_MAX = 10  # 정리 결과 목록 하나의 항목 수
_WEEKDAYS = "월화수목금토일"
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class DigestError(DomainError):
    """AI 응답이 약속한 형식이 아님."""


class TodoOwner(StrEnum):
    ME = "me"
    OTHER = "other"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return {"me": "나", "other": "상대", "unknown": "미정"}[self.value]


@dataclass(frozen=True, slots=True)
class DigestRequest:
    who: str
    what: str
    due: date | None = None


@dataclass(frozen=True, slots=True)
class DigestTodo:
    owner: TodoOwner
    text: str
    due: date | None = None


@dataclass(frozen=True, slots=True)
class MailDigest:
    mail_id: str
    headline: str
    summary: str
    requests: tuple[DigestRequest, ...]
    responses: tuple[str, ...]
    todos: tuple[DigestTodo, ...]
    cautions: tuple[str, ...]
    model: str
    prompt_version: str
    input_hash: str
    used_body: bool
    created_at: datetime

    def to_data(self) -> dict[str, Any]:
        """저장용 JSON — 정리 결과 필드만 (메타는 따로 저장)."""
        return {
            "headline": self.headline,
            "summary": self.summary,
            "requests": [{"who": r.who, "what": r.what, "due": _iso(r.due)} for r in self.requests],
            "responses": list(self.responses),
            "todos": [
                {"owner": t.owner.value, "text": t.text, "due": _iso(t.due)} for t in self.todos
            ],
            "cautions": list(self.cautions),
        }


@dataclass(frozen=True, slots=True)
class DigestInput:
    """AI 에 보낼 글과 본문을 보냈는지."""

    text: str
    used_body: bool

    def hash(self, model: str) -> str:
        key = f"{PROMPT_VERSION}\n{model}\n{self.text}"
        return hashlib.sha256(key.encode()).hexdigest()


SYSTEM_PROMPT = """\
당신은 한국 IT 회사 실무자의 업무 메일을 정리하는 비서입니다.
받은 메일 한 통을 읽고, 메일을 받은 사람('나')이 빨리 파악하고 대응할 수 있게 정리합니다.

규칙
- 한국어로 짧고 구체적으로 씁니다. 메일에 없는 사실은 지어내지 않습니다.
- headline: 무슨 메일인지 한 줄 (40자 안팎).
- summary: 핵심 내용 2~4문장. 인사말·서명·광고 문구는 뺍니다.
- requests: 메일에서 요청한 것. who = 요청한 사람(이름이나 회사), what = 무엇을 요청했는지,
  due = 기한. 나 말고 다른 사람에게 한 요청이면 what 에 누구에게 한 요청인지 드러나게 씁니다.
  요청이 없으면 빈 목록.
- responses: 내가 할 수 있는 대응 방안 1~3가지를 구체적인 행동으로
  (예: "수정 견적서를 금요일까지 회신"). 대응이 필요 없으면 빈 목록.
- todos: 할 일 후보. owner = me(내가 할 일) / other(상대나 다른 사람이 할 일) / unknown.
- cautions: 놓치면 안 되는 점(기한·조건·금액·바뀐 내용 등). 없으면 빈 목록.
- due 는 YYYY-MM-DD. "금요일까지", "다음 주 화요일" 같은 표현은 메일 날짜를 기준으로 계산합니다.
  기한이 없거나 알 수 없으면 빈 문자열.
- [본문]이 없으면 제목과 메타데이터로만 정리하고, summary 에 제목 기준 짐작임을 밝힙니다.
- [이전 메일 인용] 부분은 맥락 참고용입니다. 정리 대상은 이번 메일에서 새로 쓴 내용입니다.
"""

_STR: dict[str, Any] = {"type": "string"}
_DUE: dict[str, Any] = {"type": "string", "description": "YYYY-MM-DD 또는 빈 문자열"}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


OUTPUT_SCHEMA: dict[str, Any] = _obj(
    {
        "headline": _STR,
        "summary": _STR,
        "requests": {"type": "array", "items": _obj({"who": _STR, "what": _STR, "due": _DUE})},
        "responses": {"type": "array", "items": _STR},
        "todos": {
            "type": "array",
            "items": _obj(
                {
                    "owner": {"type": "string", "enum": [o.value for o in TodoOwner]},
                    "text": _STR,
                    "due": _DUE,
                }
            ),
        },
        "cautions": {"type": "array", "items": _STR},
    }
)


def build_input(
    mail: Mail,
    body: str | None,
    *,
    me_name: str,
    me_emails: Sequence[str],
    tz: tzinfo,
) -> DigestInput:
    """body = None 이면 본문을 보내지 않는다 (제목·메타데이터만)."""
    lines = [f"나: {me_name or '(이름 없음)'} ({', '.join(me_emails) or '주소 없음'})"]
    at = mail.at.astimezone(tz)
    lines.append(f"메일 날짜: {at:%Y-%m-%d} ({_WEEKDAYS[at.weekday()]}) {at:%H:%M}")
    lines.append(f"제목: {mail.subject or '(제목 없음)'}")
    lines.append(f"보낸 사람: {mail.sender or '(없음)'}")
    if mail.to:
        lines.append(f"받는 사람: {_addrs(mail.to)}")
    if mail.cc:
        lines.append(f"참조: {_addrs(mail.cc)}")
    files = [a.filename for a in mail.attachments if not a.inline]
    if files:
        lines.append(f"첨부: {', '.join(files)}")
    if body is None:
        lines += ["", "[본문]", "(보내지 않음 — 제목·메타데이터만)"]
        return DigestInput("\n".join(lines), used_body=False)
    parts = split_body(body)
    main = "\n".join(p for p in (parts.head, parts.rest) if p)
    lines += ["", "[본문]", _clip(main, BODY_MAX_CHARS) or "(비어 있음)"]
    if parts.quoted:
        lines += ["", "[이전 메일 인용 — 참고용]", _clip(parts.quoted, QUOTE_MAX_CHARS)]
    return DigestInput("\n".join(lines), used_body=True)


def parse_digest(
    data: Mapping[str, Any],
    *,
    mail_id: str,
    model: str,
    input_hash: str,
    used_body: bool,
    now: datetime,
) -> MailDigest:
    """AI 응답(JSON)을 검사해 정리 결과로. 필수 글이 없으면 DigestError."""
    headline = _text(data.get("headline"))
    summary = _text(data.get("summary"))
    if not headline and not summary:
        raise DigestError("AI 응답에 요약이 없습니다")
    return MailDigest(
        mail_id=mail_id,
        headline=headline or summary.split("\n")[0][:80],
        summary=summary,
        requests=tuple(
            DigestRequest(who=_text(r.get("who")), what=what, due=_due(r.get("due")))
            for r in _objects(data.get("requests"))
            if (what := _text(r.get("what")))
        ),
        responses=_texts(data.get("responses")),
        todos=tuple(
            DigestTodo(owner=_owner(t.get("owner")), text=text, due=_due(t.get("due")))
            for t in _objects(data.get("todos"))
            if (text := _text(t.get("text")))
        ),
        cautions=_texts(data.get("cautions")),
        model=model,
        prompt_version=PROMPT_VERSION,
        input_hash=input_hash,
        used_body=used_body,
        created_at=now,
    )


def digest_from_data(
    data: Mapping[str, Any],
    *,
    mail_id: str,
    model: str,
    prompt_version: str,
    input_hash: str,
    used_body: bool,
    created_at: datetime,
) -> MailDigest:
    """저장한 JSON 에서 다시 만든다 (`to_data` 의 반대)."""
    digest = parse_digest(
        data,
        mail_id=mail_id,
        model=model,
        input_hash=input_hash,
        used_body=used_body,
        now=created_at,
    )
    return replace(digest, prompt_version=prompt_version)


# ---------------------------------------------------------------- 검사 도우미


def _addrs(items: Sequence[Address]) -> str:
    return ", ".join(str(a) for a in items[:20]) + (" 외" if len(items) > 20 else "")


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "\n(이하 생략)"


def _text(value: object) -> str:
    return value.strip()[:TEXT_MAX] if isinstance(value, str) else ""


def _texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(t for v in value[:LIST_MAX] if (t := _text(v)))


def _objects(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [v for v in value[:LIST_MAX] if isinstance(v, Mapping)]


def _due(value: object) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:  # 2026-02-30 같은 없는 날짜
        return None


def _owner(value: object) -> TodoOwner:
    try:
        return TodoOwner(str(value))
    except ValueError:
        return TodoOwner.UNKNOWN


def _iso(d: date | None) -> str:
    return d.isoformat() if d else ""
