"""설정 파일 만들기 (`dpm init`).

만든 TOML 은 저장하기 전에 `Settings` 로 다시 읽어 검증한다 — 마법사가 잘못된 파일을 남기지 않게.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from dpm.core.config import DEFAULT_PORT, AIConfig, Settings
from dpm.core.errors import ConfigError

AIProvider = Literal["anthropic", "claude_cli", "none"]

_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


def toml_str(value: str) -> str:
    """TOML 기본 문자열 ("...")."""
    out = []
    for ch in value:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


@dataclass(frozen=True, slots=True)
class MailAccountAnswers:
    """imap: host·user / eml_dir: path (eml 파일이 쌓이는 폴더, ADR 0009)."""

    name: str
    host: str = ""
    user: str = ""
    kind: Literal["imap", "eml_dir"] = "imap"
    path: str = ""


@dataclass(frozen=True, slots=True)
class InitAnswers:
    name: str
    emails: list[str] = field(default_factory=list)
    port: int = DEFAULT_PORT
    ai_provider: AIProvider = "none"
    mail_account: MailAccountAnswers | None = None


def parse_emails(text: str) -> list[str]:
    """'a@x.com, b@x.com' → ['a@x.com', 'b@x.com'] (빈 항목·중복 제거, 순서 유지)."""
    seen: dict[str, None] = {}
    for part in text.replace(";", ",").split(","):
        email = part.strip()
        if email:
            seen.setdefault(email, None)
    return list(seen)


def render_config(answers: InitAnswers) -> str:
    emails = ", ".join(toml_str(e) for e in answers.emails)
    ai_enabled = "true" if answers.ai_provider != "none" else "false"
    lines = [
        "# DPM 설정 파일 — `dpm init` 으로 만듦",
        "# 항목 설명은 config.example.toml 참고.",
        "# 비밀번호·API 키는 여기 적지 않는다 → dpm secret set <이름>",
        "",
        "[me]",
        f"name = {toml_str(answers.name)}",
        f"emails = [{emails}]",
        "",
        "[server]",
        f"port = {answers.port}",
        "",
        "[paths]                      # 비우면 기본 위치",
        'data_dir = ""',
        'backup_dir = ""',
        "",
    ]
    if answers.mail_account is not None:
        acc = answers.mail_account
        lines += [
            "[[mail.accounts]]",
            f"name = {toml_str(acc.name)}",
            f"kind = {toml_str(acc.kind)}",
        ]
        if acc.kind == "eml_dir":
            lines.append(f"path = {toml_str(acc.path)}   # 휴지통 등 받은·보낸 밖 폴더는 읽지 않음")
        else:
            lines += [f"host = {toml_str(acc.host)}", f"user = {toml_str(acc.user)}"]
        lines += [
            'folders = { inbox = "INBOX", sent = "auto" }',
            "interval_min = 10",
            "initial_days = 30            # 처음 수집할 때 거슬러 올라갈 날 수",
            "",
        ]
    lines += [
        "[ai]",
        f"enabled = {ai_enabled}",
        f"provider = {toml_str(answers.ai_provider)}",
        f"model_fast = {toml_str(AIConfig().model_fast)}",
        f"model_digest = {toml_str(AIConfig().model_digest)}   # 받은 메일 정리",
        "send_body = false            # true 면 메일 본문도 AI 로 보낸다 (기본: 제목·메타데이터만)",
        "daily_budget_usd = 1.0       # 하루 AI 비용 상한(달러, 추정)",
        "digest_auto = false          # true 면 수집할 때 처리함의 새 업무 메일을 자동 정리",
        "",
        "[calendar]",
        "enabled = false",
        "",
        "[notify.slack]",
        "enabled = false",
        "",
    ]
    return "\n".join(lines)


def validate_config_text(text: str) -> Settings:
    try:
        return Settings(**tomllib.loads(text))
    except (tomllib.TOMLDecodeError, ValidationError) as exc:
        raise ConfigError(f"만든 설정이 올바르지 않습니다:\n{exc}") from exc


def write_config(path: Path, text: str, *, overwrite: bool = False) -> Path | None:
    """검증한 뒤 원자적으로 저장한다. 덮어쓰면 기존 파일을 .bak 으로 남기고 그 경로를 돌려준다."""
    validate_config_text(text)
    if path.exists() and not overwrite:
        raise ConfigError(f"설정 파일이 이미 있습니다: {path}")
    backup: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            backup = _free_backup_name(path)
            path.replace(backup)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except OSError as exc:
        raise ConfigError(f"설정 파일을 저장할 수 없습니다: {path} ({exc.strerror})") from exc
    return backup


def _free_backup_name(path: Path) -> Path:
    candidate = path.with_name(path.name + ".bak")
    n = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.bak{n}")
        n += 1
    return candidate
