"""메일 규칙 분류 (2-4, ADR 0010) — 점수 → 판정 → 스레드 전파. 순수 로직만.

- 점수: 프로젝트마다 신호(제목 패턴·도메인·키워드·참여자·폴더·제외어) 가중치 합
- 판정: 1위 ≥ 최소 점수 그리고 (1위 - 2위) ≥ 최소 차이 → 규칙, 후보만 있으면 저신뢰
- 종류: 내 메모 → 광고 → 업무 → 기타 순으로 처음 맞는 것
- 스레드: 규칙으로 정해진 메일의 표로 스레드 프로젝트를 정하고, 프로젝트 없는 업무·기타 메일에 전파
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum

from dpm.domain.mail_store import Mail, MailDirection
from dpm.domain.traits import domain_hits, folder_hits, keyword_hits, subject_hits

_AD = re.compile(r"^\s*[(\[]\s*광고\s*[)\]]")


class MailCategory(StrEnum):
    WORK = "work"
    NOTE = "note"
    AD = "ad"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {"work": "업무", "note": "내 메모", "ad": "광고", "other": "기타"}[self.value]


class Verdict(StrEnum):
    MANUAL = "manual"
    RULE = "rule"
    THREAD = "thread"
    AMBIGUOUS = "ambiguous"
    NONE = "none"

    @property
    def label(self) -> str:
        return _VERDICT_LABELS[self]


_VERDICT_LABELS = {
    Verdict.MANUAL: "수동 지정",
    Verdict.RULE: "규칙",
    Verdict.THREAD: "스레드 전파",
    Verdict.AMBIGUOUS: "저신뢰",
    Verdict.NONE: "후보 없음",
}


@dataclass(frozen=True, slots=True)
class Weights:
    """신호 종류별 가중치와 판정 기준 (ADR 0008 시작값, 설정 `[mail.classifier]`)."""

    subject_pattern: float = 3.0
    domain: float = 3.0
    keyword_subject: float = 2.0
    keyword_body: float = 0.5
    participant: float = 1.0
    folder: float = 3.0
    exclude: float = 2.0  # 빼는 점수 (양수로 적는다)
    min_score: float = 3.0
    min_margin: float = 1.5


@dataclass(frozen=True, slots=True)
class ProjectRules:
    """프로젝트 하나의 분류 규칙 (특성 프로필 + 자동 도메인 + 멤버 주소)."""

    project_id: str
    subject_patterns: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()  # 소문자 주소
    folders: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not any(
            (self.subject_patterns, self.keywords, self.domains, self.participants, self.folders)
        )


@dataclass(frozen=True, slots=True)
class RuleSet:
    """분류 한 번에 쓰는 입력 전체. fingerprint 가 같으면 결과도 같다."""

    projects: tuple[ProjectRules, ...] = ()
    weights: Weights = field(default_factory=Weights)
    my_addresses: frozenset[str] = frozenset()  # 소문자
    work_domains: frozenset[str] = frozenset()

    def fingerprint(self) -> str:
        data = {
            "projects": [asdict(p) for p in sorted(self.projects, key=lambda p: p.project_id)],
            "weights": asdict(self.weights),
            "me": sorted(self.my_addresses),
            "work": sorted(self.work_domains),
        }
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Candidate:
    project_id: str
    score: float
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MailClassification:
    mail_id: str
    category: MailCategory
    project_id: str | None
    verdict: Verdict
    score: float = 0.0  # 1위 후보 점수
    candidates: tuple[Candidate, ...] = ()


@dataclass(frozen=True, slots=True)
class ThreadAssignment:
    """사람이 스레드에 정한 것 (2-7). 규칙보다 항상 우선한다.

    project_id 가 None 이면 '업무 아님' — 미분류함에서 뺀다.
    """

    thread_id: str
    project_id: str | None
    assigned_at: datetime

    @property
    def not_work(self) -> bool:
        return self.project_id is None


@dataclass(frozen=True, slots=True)
class ThreadClassification:
    thread_id: str
    category: MailCategory
    project_id: str | None
    verdict: Verdict

    @property
    def unclassified(self) -> bool:
        """미분류함 대상: 업무인데 프로젝트가 없음."""
        return self.category is MailCategory.WORK and self.project_id is None


# ------------------------------------------------------------------ 점수


def _fmt(value: float) -> str:
    return f"{value:+g}"


def body_text(mail: Mail, extra: str = "") -> str:
    """'본문 쪽' 신호에 쓰는 글자 — 본문은 저장하지 않으므로 첨부 이름 (+ 2-3 요약)."""
    names = [a.filename for a in mail.attachments if not a.inline]
    return "\n".join([*names, extra]).strip()


def mailbox_of(mail: Mail) -> str:
    """원문이 있는 폴더 (예: 'Inbox/고객A')."""
    return mail.source_ref.rsplit("/", 1)[0] if "/" in mail.source_ref else ""


def _counterparts(mail: Mail) -> list[str]:
    """도메인을 볼 주소: 받은 메일은 보낸 사람, 보낸 메일은 받는 사람·참조."""
    if mail.direction is MailDirection.OUT:
        return [a.email for a in (*mail.to, *mail.cc)]
    return [mail.sender.email] if mail.sender else []


def _addresses(mail: Mail) -> list[str]:
    sender = [mail.sender.email] if mail.sender else []
    return [a.lower() for a in sender + [a.email for a in (*mail.to, *mail.cc)] if a]


def score_project(
    mail: Mail, rules: ProjectRules, w: Weights, *, mine: Collection[str], body: str
) -> Candidate:
    score = 0.0
    why: list[str] = []

    def add(value: float, label: str) -> None:
        nonlocal score
        score += value
        why.append(f"{label} {_fmt(value)}")

    for pattern in rules.subject_patterns:
        if subject_hits(pattern, mail.subject):
            add(w.subject_pattern, f"제목 패턴 /{pattern}/")
    for kw in rules.keywords:
        if keyword_hits(kw, mail.subject):
            add(w.keyword_subject, f"제목 키워드 '{kw}'")
        elif body and keyword_hits(kw, body):
            add(w.keyword_body, f"첨부·요약 키워드 '{kw}'")
    counterparts = _counterparts(mail)
    for domain in rules.domains:
        if any(domain_hits(domain, a) for a in counterparts):
            add(w.domain, f"도메인 {domain}")
    addresses = set(_addresses(mail)) - set(mine)
    for person in rules.participants:
        if person in addresses:
            add(w.participant, f"참여자 {person}")
    box = mailbox_of(mail)
    for folder in rules.folders:
        if box and folder_hits(folder, box):
            add(w.folder, f"폴더 {folder}")
    for ex in rules.excludes:
        if keyword_hits(ex, mail.subject) or (body and keyword_hits(ex, body)):
            add(-w.exclude, f"제외어 '{ex}'")
    return Candidate(rules.project_id, round(score, 1), tuple(why))


def score_mail(mail: Mail, rules: RuleSet, *, extra: str = "") -> list[Candidate]:
    """점수가 0보다 큰 프로젝트 후보, 높은 순 (같으면 규칙 순서)."""
    body = body_text(mail, extra)
    found = [
        score_project(mail, p, rules.weights, mine=rules.my_addresses, body=body)
        for p in rules.projects
    ]
    return sorted((c for c in found if c.score > 0), key=lambda c: -c.score)


def decide(candidates: Sequence[Candidate], w: Weights) -> tuple[str | None, Verdict]:
    if not candidates:
        return None, Verdict.NONE
    first = candidates[0]
    second = candidates[1].score if len(candidates) > 1 else 0.0
    if first.score >= w.min_score and round(first.score - second, 1) >= w.min_margin:
        return first.project_id, Verdict.RULE
    return None, Verdict.AMBIGUOUS


# ------------------------------------------------------------------ 종류


def _domain(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower()


def category_of(mail: Mail, rules: RuleSet, *, matched: bool) -> MailCategory:
    mine = rules.my_addresses
    addresses = _addresses(mail)
    sender = mail.sender.email.lower() if mail.sender else ""
    if sender and sender in mine and all(a in mine for a in addresses):
        return MailCategory.NOTE
    if _AD.match(mail.subject):
        return MailCategory.AD
    if matched:
        return MailCategory.WORK
    work = rules.work_domains | {_domain(a) for a in mine}
    others = [a for a in addresses if a not in mine]
    if any(domain_hits(d, a) for a in others for d in work):
        return MailCategory.WORK
    return MailCategory.OTHER


def classify_mail(mail: Mail, rules: RuleSet, *, extra: str = "") -> MailClassification:
    candidates = tuple(score_mail(mail, rules, extra=extra))
    project, verdict = decide(candidates, rules.weights)
    category = category_of(mail, rules, matched=project is not None)
    if category is MailCategory.AD:
        project, verdict = None, Verdict.NONE
    top = candidates[0].score if candidates else 0.0
    return MailClassification(mail.id, category, project, verdict, top, candidates)


# ------------------------------------------------------------------ 스레드


def classify_thread(
    thread_id: str,
    mails: Sequence[Mail],
    rules: RuleSet,
    *,
    assignment: ThreadAssignment | None = None,
) -> tuple[ThreadClassification, list[MailClassification]]:
    """mails 는 오래된 것부터. assignment = 사람의 지정 (항상 이긴다, 2-7).

    '업무 아님' 지정이면 스레드는 기타·프로젝트 없음. 메일별 결과(근거)는 규칙 그대로 둔다.
    """
    results = [classify_mail(m, rules) for m in mails]
    if assignment is not None and assignment.not_work:
        return ThreadClassification(thread_id, MailCategory.OTHER, None, Verdict.MANUAL), results
    manual = assignment.project_id if assignment is not None else None
    votes: dict[str, float] = {}
    for r in results:
        if r.project_id is not None and r.verdict is Verdict.RULE:
            votes[r.project_id] = votes.get(r.project_id, 0.0) + 1 + r.score / 100
    winner = manual or (max(votes, key=lambda p: votes[p]) if votes else None)
    spread = (MailCategory.WORK, MailCategory.OTHER)
    if winner is not None:
        results = [
            MailClassification(
                r.mail_id, MailCategory.WORK, winner, Verdict.THREAD, r.score, r.candidates
            )
            if r.project_id is None and r.category in spread
            else r
            for r in results
        ]
    if manual is not None:
        verdict = Verdict.MANUAL
    elif winner is not None:
        verdict = Verdict.RULE
    elif any(r.verdict is Verdict.AMBIGUOUS for r in results):
        verdict = Verdict.AMBIGUOUS
    else:
        verdict = Verdict.NONE
    if any(r.category is MailCategory.WORK for r in results):
        category = MailCategory.WORK
    else:
        category = results[-1].category if results else MailCategory.OTHER
    return ThreadClassification(thread_id, category, winner, verdict), results
