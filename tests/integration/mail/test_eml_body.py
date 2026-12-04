"""원문 읽기·본문 글자 꺼내기 — 폴더 밖 접근 차단, HTML 은 글자로만, 한국어 문자셋."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dpm.adapters.mail.body import extract_body, html_to_text
from dpm.adapters.mail.eml_dir import EmlDirSource
from dpm.core.errors import MailSourceError
from tests.fakes.eml import eml_bytes, write_eml

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def with_body(content_type: str, body: bytes, cte: str = "8bit") -> bytes:
    data = eml_bytes(body=body)
    return data.replace(
        b"Content-Type: text/plain; charset=utf-8",
        f"Content-Type: {content_type}\r\nContent-Transfer-Encoding: {cte}".encode(),
    )


def test_plain_본문() -> None:
    body = extract_body(
        with_body("text/plain; charset=utf-8", "안녕하세요\r\n\r\n\r\n\r\n감사합니다".encode())
    )

    assert body.text == "안녕하세요\n\n감사합니다"
    assert not body.from_html and not body.truncated


@pytest.mark.parametrize("charset", ["ks_c_5601-1987", "euc-kr", "x-unknown"])
def test_한국어_문자셋은_CP949_로(charset: str) -> None:
    data = with_body(f"text/plain; charset={charset}", "견적 요청드립니다".encode("cp949"))

    assert extract_body(data).text == "견적 요청드립니다"


def test_HTML_은_스크립트·스타일을_빼고_글자만() -> None:
    html = (
        "<html><head><style>p{color:red}</style><title>t</title></head><body>"
        "<p>첫 줄&nbsp;입니다</p><script>alert(1)</script><div>둘째 &lt;줄&gt;</div>"
        '<img src="https://tracker.example/x.png"><table><tr><td>a</td><td>b</td></tr></table>'
        "</body></html>"
    )
    body = extract_body(with_body("text/html; charset=utf-8", html.encode()))

    assert body.from_html
    assert "alert" not in body.text and "color" not in body.text and "tracker" not in body.text
    assert "첫 줄 입니다" in body.text and "둘째 <줄>" in body.text
    assert "a b" in body.text


def test_긴_본문은_자른다() -> None:
    body = extract_body(with_body("text/plain; charset=utf-8", b"x" * 100), max_chars=10)

    assert (body.text, body.truncated) == ("x" * 10, True)


def test_html_to_text_줄바꿈() -> None:
    assert html_to_text("a<br>b<p>c</p>d") == "a\nb\nc\nd"


@pytest.fixture
def source(tmp_path: Path) -> EmlDirSource:
    write_eml(tmp_path / "mail", "Inbox/a.eml", eml_bytes(body=b"hello"), mtime=NOW)
    (tmp_path / "secret.eml").write_bytes(b"outside")
    (tmp_path / "mail" / "Inbox" / "note.txt").write_text("x")
    return EmlDirSource("회사", tmp_path / "mail")


def test_원문과_본문을_읽는다(source: EmlDirSource) -> None:
    assert source.original("Inbox/a.eml").endswith(b"hello\r\n")
    assert source.body("Inbox/a.eml").text == "hello"


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ("../secret.eml", "폴더 밖"),  # 루트 밖
        ("Inbox/note.txt", "폴더 밖"),  # eml 아님
        ("Inbox/gone.eml", "원문 파일이 없습니다"),  # 옮겨졌거나 지워짐
    ],
)
def test_원문_경로_검사(source: EmlDirSource, ref: str, message: str) -> None:
    with pytest.raises(MailSourceError, match=message):
        source.original(ref)
