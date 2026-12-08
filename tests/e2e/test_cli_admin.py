"""`dpm init / doctor / migrate / backup / restore / serve` e2e (CliRunner, 임시 폴더)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result
from typer.testing import CliRunner

from dpm.adapters.db.migrations import head_revision
from dpm.bootstrap import Container
from dpm.cli import EXIT_ERROR, EXIT_NOT_FOUND, app
from dpm.core.config import (
    CONFIG_ENV_VAR,
    MailAccount,
    MailConfig,
    MailFolders,
    PathsConfig,
    Settings,
    load_settings,
)
from dpm.core.config_writer import InitAnswers, render_config, write_config
from tests.fakes.clock import DEFAULT_STAMP, FixedClock
from tests.fakes.eml import eml_bytes, write_eml
from tests.fakes.imap import FakeImapConnection, FakeImapServer
from tests.fakes.keyring_backend import MemoryKeyring, keyring_backend
from tests.fakes.secrets import InMemorySecretStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def _memory_keyring() -> Iterator[None]:
    with keyring_backend(MemoryKeyring()):
        yield


@pytest.fixture
def port_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """PC 의 실제 포트 사용 여부와 상관없이 테스트한다. state["value"] 를 바꿔 상황을 만든다."""
    state = {"value": "free"}
    monkeypatch.setattr("dpm.bootstrap.probe_port", lambda host, port: state["value"])
    return state


@pytest.fixture
def config_path(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    write_config(path, render_config(InitAnswers(name="홍길동")))
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(paths=PathsConfig(data_dir=tmp_path / "data"))


@pytest.fixture
def dpm(config_path: Path, settings: Settings, port_state: dict[str, str]) -> Callable[..., Result]:
    """호출마다 새 Container 로 명령을 실행한다 (실제 프로세스처럼)."""

    def run(*args: str, input: str | None = None, **container_kw: Any) -> Result:
        kw: dict[str, Any] = {
            "config_path": config_path,
            "settings": settings,
            "clock": FixedClock(),
            "secret_store": InMemorySecretStore(),
        }
        kw.update(container_kw)
        container = Container(**kw)
        try:
            return runner.invoke(app, list(args), input=input, obj=container)
        finally:
            container.close()

    return run


# ---------------------------------------------------------------- init


@pytest.fixture
def init_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "새설정" / "config.toml"
    monkeypatch.setenv(CONFIG_ENV_VAR, str(path))
    return path


def test_init은_기본값으로_설정_파일을_만든다(init_target: Path) -> None:
    result = runner.invoke(app, ["init"], input="홍길동\nme@x.com, alias@x.com\n\n\n\n")

    assert result.exit_code == 0, result.output
    s = load_settings(init_target)
    assert s.me.name == "홍길동"
    assert s.me.emails == ["me@x.com", "alias@x.com"]
    assert (s.server.port, s.ai.provider, s.ai.enabled) == (8790, "none", False)
    assert "dpm doctor" in result.output
    assert "secret set" not in result.output


def test_init_메일_계정과_API_키_안내(init_target: Path) -> None:
    answers = "홍길동\nme@x.com\n9000\nanthropic\nimap\n회사\nimap.x.com\n\n"

    result = runner.invoke(app, ["init"], input=answers)

    assert result.exit_code == 0, result.output
    [account] = load_settings(init_target).mail.accounts
    assert (account.name, account.host, account.user) == ("회사", "imap.x.com", "me@x.com")
    assert "dpm secret set mail:회사" in result.output
    assert "dpm secret set anthropic" in result.output


def test_init_eml_폴더_계정은_비밀번호_안내가_없다(init_target: Path, tmp_path: Path) -> None:
    folder = tmp_path / "Mail Backup"  # 공백·따옴표 붙여 넣기도 받는다
    folder.mkdir()
    missing = tmp_path / "없는폴더"
    answers = f'홍길동\n\n\n\neml_dir\n\n"{missing}"\nn\n"{folder}"\n'

    result = runner.invoke(app, ["init"], input=answers)

    assert result.exit_code == 0, result.output
    assert "폴더가 없습니다" in result.output  # 없는 폴더는 한 번 되묻는다
    [account] = load_settings(init_target).mail.accounts
    assert (account.name, account.kind, account.path) == ("회사", "eml_dir", folder)
    assert "secret set" not in result.output


def test_init_목록에_없는_AI_방식은_다시_묻는다(init_target: Path) -> None:
    result = runner.invoke(app, ["init"], input="a\n\n\nopenai\nclaude_cli\n\n")

    assert result.exit_code == 0, result.output
    assert load_settings(init_target).ai.provider == "claude_cli"


def test_init_이미_있으면_멈추고_force면_bak을_남긴다(init_target: Path) -> None:
    init_target.parent.mkdir(parents=True)
    init_target.write_text('[me]\nname = "예전"\n', encoding="utf-8")

    refused = runner.invoke(app, ["init"], input="새\n\n\n\n\n")
    forced = runner.invoke(app, ["init", "--force"], input="새\n\n\n\n\n")

    assert refused.exit_code == EXIT_NOT_FOUND
    assert "--force" in refused.output
    assert forced.exit_code == 0, forced.output
    assert load_settings(init_target).me.name == "새"
    assert 'name = "예전"' in init_target.with_name("config.toml.bak").read_text(encoding="utf-8")


# ---------------------------------------------------------------- doctor


def test_doctor_정상_설정이면_종료코드_0(dpm: Callable[..., Result], settings: Settings) -> None:
    result = dpm("doctor")

    assert result.exit_code == 0, result.output
    for name in ("설정 파일", "데이터 폴더", "DB", "keyring", "비밀값"):
        assert name in result.output
    assert "→ dpm serve 또는 dpm migrate 로 생성" in result.output  # DB 아직 없음 경고
    assert "실패 0" in result.output
    assert not settings.db_path.exists()  # doctor 는 DB 를 만들지 않음


def test_doctor_eml_폴더_계정을_읽기_전용으로_점검한다(
    dpm: Callable[..., Result], tmp_path: Path
) -> None:
    mail_root = tmp_path / "MailBackup"
    now = FixedClock().now()
    write_eml(mail_root, "Inbox/2026/a.eml", eml_bytes(), mtime=now - timedelta(days=1))
    write_eml(mail_root, "Sent/2026/b.eml", eml_bytes(), mtime=now - timedelta(days=2))
    before = sorted(p.stat().st_mtime_ns for p in mail_root.rglob("*.eml"))
    settings = Settings(
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(
            accounts=[
                MailAccount(name="회사", kind="eml_dir", path=mail_root),
                MailAccount(name="옛서버", host="imap.x"),
            ]
        ),
    )

    result = dpm("doctor", settings=settings)

    assert "메일 '회사'" in result.output
    assert "받은편지함(Inbox) 1개" in result.output
    assert "보낸편지함(Sent) 1개" in result.output
    assert "user(로그인 주소)가 필요합니다" in result.output  # 옛서버 — 접속 전에 막힘
    assert sorted(p.stat().st_mtime_ns for p in mail_root.rglob("*.eml")) == before
    assert not settings.db_path.exists()


def test_doctor_imap_계정은_비밀번호가_없으면_안내한다(
    dpm: Callable[..., Result], tmp_path: Path
) -> None:
    settings = Settings(
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(
            accounts=[MailAccount(name="지메일", host="imap.gmail.com", user="me@gmail.com")]
        ),
    )

    result = dpm("doctor", settings=settings)

    assert "dpm secret set mail:지메일" in result.output


def test_imap_계정은_keyring_비밀번호로_접속해_라벨을_가져온다(
    dpm: Callable[..., Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = FakeImapServer()
    server.folder("[Gmail]/Sent Mail", flags=["\\SENT"])
    now = FixedClock().now()
    server.add("업무라벨", eml_bytes(message_id="<g1@x>"), date=now - timedelta(days=1))
    logins: list[tuple[str, str, str]] = []

    def fake_open(host: str, user: str, password: str, **_: object) -> FakeImapConnection:
        logins.append((host, user, password))
        return server.connect()

    monkeypatch.setattr("dpm.bootstrap.ImaplibConnection.open", fake_open)
    settings = Settings(
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(
            accounts=[
                MailAccount(
                    name="지메일",
                    host="imap.gmail.com",
                    user="me@gmail.com",
                    folders=MailFolders(inbox="업무라벨"),
                )
            ]
        ),
    )
    secrets = InMemorySecretStore({"mail:지메일": "app-pw"})

    doctor = dpm("doctor", settings=settings, secret_store=secrets)
    fetched = dpm("mail", "fetch", settings=settings, secret_store=secrets)

    assert "받은편지함(업무라벨) 1개" in doctor.output
    assert fetched.exit_code == 0, fetched.output
    assert "app-pw" not in doctor.output + fetched.output
    assert logins[0] == ("imap.gmail.com", "me@gmail.com", "app-pw")
    assert server.closed == server.opened


def test_mail_fetch는_eml_폴더에서_가져와_DB_에_저장한다(
    dpm: Callable[..., Result], tmp_path: Path
) -> None:
    mail_root = tmp_path / "MailBackup"
    now = FixedClock().now()
    write_eml(
        mail_root, "Inbox/a.eml", eml_bytes(message_id="<a@x>"), mtime=now - timedelta(hours=1)
    )
    write_eml(
        mail_root, "Trash/t.eml", eml_bytes(message_id="<t@x>"), mtime=now - timedelta(hours=1)
    )
    settings = Settings(
        paths=PathsConfig(data_dir=tmp_path / "data"),
        mail=MailConfig(accounts=[MailAccount(name="회사", kind="eml_dir", path=mail_root)]),
    )

    first = dpm("mail", "fetch", settings=settings)
    second = dpm("mail", "fetch", "--account", "회사", settings=settings)
    unknown = dpm("mail", "fetch", "--account", "없음", settings=settings)

    assert first.exit_code == 0, first.output
    assert "회사: 새 메일 1 · 중복 0" in first.output  # 휴지통은 읽지 않음
    assert "분류: 스레드 1 · 프로젝트 0 · 미분류 0" in first.output  # 수집 뒤 바로 분류
    assert "회사: 새 메일 0" in second.output
    assert "분류: 바뀐 스레드 없음" in second.output
    assert unknown.exit_code == EXIT_ERROR
    assert "수집할 수 있는 메일 계정이 아닙니다" in unknown.output

    again = dpm("mail", "classify", settings=settings)
    everything = dpm("mail", "classify", "--all", settings=settings)
    assert again.exit_code == 0, again.output
    assert "바뀐 스레드 없음" in again.output
    assert "분류: 스레드 1" in everything.output


def test_mail_fetch_계정이_없으면_안내(dpm: Callable[..., Result]) -> None:
    result = dpm("mail", "fetch")

    assert result.exit_code == EXIT_ERROR
    assert "수집할 메일 계정이 없습니다" in result.output


def test_doctor_설정_파일이_없으면_실패(dpm: Callable[..., Result], tmp_path: Path) -> None:
    result = dpm("doctor", config_path=tmp_path / "없음.toml", settings=None)

    assert result.exit_code == EXIT_NOT_FOUND
    assert "→ dpm init" in result.output
    assert "건너뜀" in result.output


# ---------------------------------------------------------------- migrate·backup·restore


def test_migrate는_DB를_만들고_두번째는_이미_최신(dpm: Callable[..., Result]) -> None:
    first = dpm("migrate")
    second = dpm("migrate")

    assert first.exit_code == 0, first.output
    assert f"없음 → {head_revision()}" in first.output
    assert "이미 최신" in second.output


def test_backup은_백업_폴더에_파일을_만든다(dpm: Callable[..., Result], settings: Settings) -> None:
    dpm("migrate")

    result = dpm("backup")

    assert result.exit_code == 0, result.output
    expected = settings.backup_dir / f"dpm-{DEFAULT_STAMP}.db"
    assert expected.is_file()
    assert str(expected) in result.output


def test_restore_확인_후_복원한다(
    dpm: Callable[..., Result], settings: Settings, tmp_path: Path
) -> None:
    dpm("backup", "--dest", str(tmp_path / "bk"))
    backup = tmp_path / "bk" / f"dpm-{DEFAULT_STAMP}.db"

    cancelled = dpm("restore", str(backup), input="n\n")
    done = dpm("restore", str(backup), input="y\n")

    assert cancelled.exit_code == EXIT_NOT_FOUND
    assert "취소함" in cancelled.output
    assert done.exit_code == 0, done.output
    assert "복원 전 DB 사본" in done.output
    assert list((settings.backup_dir / "pre-restore").glob("dpm-pre-restore-*.db"))


def test_restore_잘못된_파일은_오류(dpm: Callable[..., Result], tmp_path: Path) -> None:
    bad = tmp_path / "bad.db"
    bad.write_text("x", encoding="utf-8")

    result = dpm("restore", str(bad), "--yes")

    assert result.exit_code == EXIT_ERROR
    assert "오류:" in result.output


# ---------------------------------------------------------------- serve


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "dpm.bootstrap.uvicorn.run", lambda target, **kw: calls.append({"target": target, **kw})
    )
    return calls


def test_serve는_127_0_0_1에_설정_포트로_띄운다(
    dpm: Callable[..., Result], uvicorn_calls: list[dict[str, Any]]
) -> None:
    result = dpm("serve")

    assert result.exit_code == 0, result.output
    [call] = uvicorn_calls
    assert call["target"] == "dpm.bootstrap:create_web_app"
    assert (call["factory"], call["host"], call["port"], call["reload"]) == (
        True,
        "127.0.0.1",
        8790,
        False,
    )


def test_serve_포트와_reload_옵션(
    dpm: Callable[..., Result], uvicorn_calls: list[dict[str, Any]]
) -> None:
    dpm("serve", "--port", "9000", "--reload")

    assert (uvicorn_calls[0]["port"], uvicorn_calls[0]["reload"]) == (9000, True)
    assert uvicorn_calls[0]["reload_dirs"]


def test_serve_잘못된_포트나_사용_중인_포트는_오류(
    dpm: Callable[..., Result], uvicorn_calls: list[dict[str, Any]], port_state: dict[str, str]
) -> None:
    bad = dpm("serve", "--port", "80")
    port_state["value"] = "dpm"
    already = dpm("serve")
    port_state["value"] = "other"
    taken = dpm("serve")

    assert bad.exit_code == EXIT_ERROR
    assert "1024~65535" in bad.output
    assert already.exit_code == EXIT_ERROR
    assert "dpm 이 이미" in already.output
    assert taken.exit_code == EXIT_ERROR
    assert "다른 프로그램이 쓰고 있습니다" in taken.output
    assert "--port" in taken.output
    assert uvicorn_calls == []


def test_다른_프로그램이_포트를_써도_restore는_막지_않는다(
    dpm: Callable[..., Result], port_state: dict[str, str], tmp_path: Path
) -> None:
    dpm("backup", "--dest", str(tmp_path / "bk"))
    port_state["value"] = "other"  # 예: 같은 포트의 다른 로컬 웹앱

    result = dpm("restore", str(tmp_path / "bk" / f"dpm-{DEFAULT_STAMP}.db"), "--yes")

    assert result.exit_code == 0, result.output
    assert "복원함" in result.output


def test_dpm_서버가_실행_중이면_restore_거부(
    dpm: Callable[..., Result], port_state: dict[str, str], tmp_path: Path
) -> None:
    port_state["value"] = "dpm"

    result = dpm("restore", str(tmp_path / "any.db"), "--yes")

    assert result.exit_code == EXIT_ERROR
    assert "서버가 실행 중" in result.output


def test_serve_설정이_없으면_init_안내(
    dpm: Callable[..., Result], uvicorn_calls: list[dict[str, Any]], tmp_path: Path
) -> None:
    result = dpm("serve", config_path=tmp_path / "없음.toml", settings=None)

    assert result.exit_code == EXIT_ERROR
    assert "dpm init" in result.output
    assert uvicorn_calls == []
