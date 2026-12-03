"""SQLite 엔진 생성."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL

log = logging.getLogger(__name__)

BUSY_TIMEOUT_MS = 5000


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)  # 한글을 그대로 저장 (DB 를 직접 볼 때 읽기 쉽게)


def _on_connect(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        mode = cur.fetchone()[0]
        if str(mode).lower() != "wal":
            # 네트워크 드라이브 등 WAL 을 지원하지 않는 위치. 동작은 하지만 동시 읽기가 느려진다.
            log.warning("SQLite WAL 모드를 켤 수 없습니다", extra={"journal_mode": mode})
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cur.execute("PRAGMA synchronous=NORMAL")  # WAL 에서 권장값
    finally:
        cur.close()


def sqlite_url(path: Path) -> URL:
    # URL.create 는 공백·한글이 들어간 Windows 경로도 그대로 다룬다
    return URL.create("sqlite", database=str(path))


def create_sqlite_engine(path: Path) -> Engine:
    """DB 파일 엔진을 만든다. 상위 폴더가 없으면 만든다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(sqlite_url(path), json_serializer=_json_dumps)
    event.listen(engine, "connect", _on_connect)
    return engine
