# ADR 0002 — 기술 스택: FastAPI + Jinja2/HTMX + SQLAlchemy

- 상태: 채택 · 날짜: 2026-12-03

## 배경
기존 시스템은 표준 라이브러리만 썼다(`http.server`, 자체 마이그레이션, 단일 HTML 3,000줄). 설치는 쉬웠지만 라우팅·검증·마이그레이션을 직접 만들어야 했고, 업무 로직이 브라우저 JS에 있어 테스트·평가가 막혔다.

## 결정
- 패키지로 배포하므로 의존성 설치 부담이 사라진다 → 검증된 라이브러리를 쓴다.
- 웹: FastAPI + Jinja2 + HTMX. 화면은 서버에서 렌더링하고 로직은 Python에만 둔다. Node 빌드 없음.
- DB: SQLite + SQLAlchemy 2.0 + Alembic.
- 설정: pydantic-settings(TOML), 비밀값: keyring, CLI: Typer, 스케줄: APScheduler.
- AI SDK는 선택 의존성(`dpm[ai]`).

## 결과
- 분류·제안 로직을 Python에서 테스트·평가할 수 있다.
- 대화형 UI가 크게 필요해지면(칸반 드래그 등) 해당 화면만 작은 JS 모듈로 보강한다. SPA 전환은 별도 ADR.
