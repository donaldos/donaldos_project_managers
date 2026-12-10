"""애플리케이션 설정 (`config.toml`).

- 설정은 이 모듈의 `Settings` 하나로만 읽는다.
- 파일 위치: 환경변수 `DPM_CONFIG` → 없으면 platformdirs 사용자 설정 폴더의 `config.toml`.
- 우선순위: 환경변수(`DPM_<섹션>__<키>`, 예: `DPM_SERVER__PORT=9000`) > 설정 파일 > 기본값.
- 비밀값(비밀번호·API 키·토큰)은 여기 두지 않는다 — keyring 에 저장한다.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from platformdirs import user_config_path, user_data_path
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from dpm.core.errors import ConfigError, ConfigNotFoundError

APP_NAME = "dpm"
CONFIG_ENV_VAR = "DPM_CONFIG"
CONFIG_FILENAME = "config.toml"
DB_FILENAME = "dpm.db"
SERVER_HOST = "127.0.0.1"  # 보안 원칙: 로컬 바인딩만 허용하므로 설정으로 바꿀 수 없다


def _empty_to_none(value: object) -> object:
    """`data_dir = ""` 처럼 빈 문자열은 '기본값 사용'으로 해석한다."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


OptionalPath = Annotated[Path | None, BeforeValidator(_empty_to_none)]


class _Section(BaseModel):
    """설정 섹션 공통: 모르는 키는 오타로 보고 거부한다."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class MeConfig(_Section):
    name: str = ""
    emails: list[str] = Field(default_factory=list)


DEFAULT_PORT = 8790  # 8765 는 기존 workspace_dashboard 가 써서 피한다 (함께 켜도 충돌 없게)


class ServerConfig(_Section):
    port: int = Field(default=DEFAULT_PORT, ge=1024, le=65535)


class PathsConfig(_Section):
    data_dir: OptionalPath = None
    backup_dir: OptionalPath = None


class MailFolders(_Section):
    inbox: str = "INBOX"
    # "auto" 면 IMAP 은 특수 폴더 플래그로, eml_dir 은 흔한 이름(Sent·보낸편지함 등)으로 찾는다
    sent: str = "auto"


MailKind = Literal["imap", "gmail", "eml_dir"]


class MailAccount(_Section):
    name: str = Field(min_length=1)
    kind: MailKind = "imap"
    host: str = ""
    user: str = ""
    # eml_dir: .eml 파일이 쌓이는 루트 폴더 (그 아래 받은·보낸 폴더) — ADR 0009
    path: OptionalPath = None
    folders: MailFolders = Field(default_factory=MailFolders)
    interval_min: int = Field(default=10, ge=1)
    # 처음 수집할 때 거슬러 올라갈 기간. 그 뒤로는 마지막 위치부터 이어받는다 (ADR 0008)
    initial_days: int = Field(default=30, ge=1, le=365)
    # 이 계정 메일을 AI 로 정리할 수 있는지 (ADR 0014). 보안 확인 전 회사 계정은 false 로
    ai: bool = True

    @model_validator(mode="after")
    def _imap_needs_host(self) -> Self:
        if self.kind == "imap" and not self.host:
            raise ValueError(f"메일 계정 '{self.name}': imap 계정에는 host 가 필요합니다")
        if self.kind == "eml_dir" and self.path is None:
            raise ValueError(
                f"메일 계정 '{self.name}': eml_dir 계정에는 path(eml 파일 폴더)가 필요합니다"
            )
        return self


class ClassifierConfig(_Section):
    """규칙 분류 가중치·판정 기준 (ADR 0008·0010). 신호 종류별로만 둔다."""

    subject_pattern: float = Field(default=3.0, ge=0, le=100)
    domain: float = Field(default=3.0, ge=0, le=100)
    keyword_subject: float = Field(default=2.0, ge=0, le=100)
    keyword_body: float = Field(default=0.5, ge=0, le=100)
    participant: float = Field(default=1.0, ge=0, le=100)
    folder: float = Field(default=3.0, ge=0, le=100)
    exclude: float = Field(default=2.0, ge=0, le=100)  # 제외어가 있으면 빼는 점수
    min_score: float = Field(default=3.0, gt=0, le=100)
    min_margin: float = Field(default=1.5, ge=0, le=100)


class MailConfig(_Section):
    accounts: list[MailAccount] = Field(default_factory=list)
    classifier: ClassifierConfig = Field(default_factory=ClassifierConfig)

    @model_validator(mode="after")
    def _unique_names(self) -> Self:
        names = [a.name for a in self.accounts]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise ValueError(f"메일 계정 이름이 중복됩니다: {', '.join(dup)}")
        return self


class AIConfig(_Section):
    enabled: bool = True
    provider: Literal["anthropic", "claude_cli", "none"] = "anthropic"
    model_fast: str = "claude-haiku-5-5"
    # 받은 메일 정리(요약·요청사항·대응방안) 모델 — ADR 0014
    model_digest: str = Field(default="claude-sonnet-5-5", min_length=1)
    # 메일 본문을 AI 로 보낼지. 기본은 보내지 않음(제목·메타데이터만) — ADR 0008
    send_body: bool = False
    # 하루(이 PC 시간대 0시부터) AI 비용 상한(달러, 추정치). 넘으면 그날은 부르지 않는다.
    # 0 = AI 호출 안 함
    daily_budget_usd: float = Field(default=1.0, ge=0)
    # 메일을 수집할 때 처리함의 정리 안 된 메일을 자동으로 정리 (한 번에 몇 통까지) — ADR 0016
    digest_auto: bool = False
    digest_auto_max: int = Field(default=10, ge=1, le=50)


class CalendarSourceConfig(_Section):
    """읽어 올 캘린더 하나 (ADR 0012). 비공개 iCal 주소는 keyring `calendar:<name>` 에."""

    name: str = Field(min_length=1)
    kind: Literal["ical"] = "ical"
    # 적으면 캘린더 이름이 같을 때만 보여 준다 (다른 캘린더 주소를 넣은 실수 방지)
    calendar_name: str = ""


class CalendarConfig(_Section):
    enabled: bool = False
    # 빈 값이면 이 PC 의 시간대. 예: "Asia/Seoul"
    timezone: str = ""
    # 대시보드: 오늘 앞뒤 며칠을 보여 줄지 (3 이면 7일)
    days_around: int = Field(default=3, ge=0, le=14)
    sources: list[CalendarSourceConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.timezone:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError(f"모르는 시간대입니다: {self.timezone}") from None
        names = [s.name for s in self.sources]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise ValueError(f"캘린더 이름이 중복됩니다: {', '.join(dup)}")
        return self


class SlackConfig(_Section):
    enabled: bool = False


class NotifyConfig(_Section):
    slack: SlackConfig = Field(default_factory=SlackConfig)


class Settings(BaseSettings):
    """`config.toml` 전체. 인스턴스는 `load_settings()` 로 만든다."""

    model_config = SettingsConfigDict(
        env_prefix="DPM_",
        env_nested_delimiter="__",
        extra="forbid",
        frozen=True,
    )

    me: MeConfig = Field(default_factory=MeConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    mail: MailConfig = Field(default_factory=MailConfig)
    ai: AIConfig = Field(default_factory=AIConfig)
    calendar: CalendarConfig = Field(default_factory=CalendarConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # 파일 내용은 init 인자로 들어온다. 환경변수가 파일보다 우선한다. .env 는 쓰지 않는다.
        return (env_settings, init_settings)

    @property
    def server_host(self) -> str:
        return SERVER_HOST

    @property
    def data_dir(self) -> Path:
        return self.paths.data_dir or user_data_path(APP_NAME, appauthor=False)

    @property
    def backup_dir(self) -> Path:
        return self.paths.backup_dir or self.data_dir / "backups"

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_FILENAME


def default_config_path() -> Path:
    """platformdirs 기준 기본 설정 파일 경로."""
    return user_config_path(APP_NAME, appauthor=False) / CONFIG_FILENAME


def resolve_config_path(environ: Mapping[str, str] | None = None) -> Path:
    """설정 파일 경로: `DPM_CONFIG` 가 있으면 그 값, 없으면 기본 경로."""
    env = os.environ if environ is None else environ
    override = env.get(CONFIG_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return default_config_path()


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigNotFoundError(
            f"설정 파일이 없습니다: {path}\n"
            f"`dpm init` 으로 만들거나 {CONFIG_ENV_VAR} 로 위치를 지정하세요."
        )
    try:
        # utf-8-sig: 메모장 등이 붙이는 BOM 을 허용
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"설정 파일을 읽을 수 없습니다: {path}\n{exc}") from exc


def load_settings(path: Path | None = None) -> Settings:
    """설정 파일을 읽어 `Settings` 를 만든다. 경로를 주지 않으면 `resolve_config_path()`."""
    config_path = path or resolve_config_path()
    data = _read_toml(config_path)
    try:
        return Settings(**data)
    except ValidationError as exc:
        raise ConfigError(f"설정 파일 내용이 올바르지 않습니다: {config_path}\n{exc}") from exc
