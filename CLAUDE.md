# CLAUDE.md — donaldos_project_managers (DPM)

개인용 업무 프로젝트 관리 도구. 프로젝트별로 **메일·이슈·Todo·일정**을 모아 한 화면에서 관리한다.
1인 로컬 사용이 기본이며, `pip`/`uv tool`로 설치하고 **설정 파일 하나(`config.toml`)** 만 바꾸면 다른 사람도 쓸 수 있어야 한다.

- 현재 단계: **1단계 완료(2026-12-04), 다음은 2단계(메일 수집·분류)** — 진행 상황은 `docs/ROADMAP.md`
- 구조와 데이터 모델: `docs/ARCHITECTURE.md` · 결정 기록: `docs/adr/`
- 기존 시스템 `D:\Dev\workspace_dashboard`는 **별개 시스템**이다. 동작·설계 아이디어를 참고만 한다 — `docs/LEGACY_REFERENCE.md` (ADR 0004)

## 명령어 (Windows PowerShell 기준)

```powershell
winget install astral-sh.uv       # uv 가 없을 때 (최초 1회)
uv sync --all-extras              # 의존성 설치
uv run dpm init                   # 설정 파일 생성 마법사 (최초 1회)
uv run dpm serve --reload         # 개발 서버 http://127.0.0.1:8790
uv run dpm doctor                 # 설정·DB·비밀값·외부 연결 점검
uv run dpm export ; uv run dpm import <파일>   # 프로젝트·담당자 내보내기·가져오기 (ADR 0007)
uv run dpm mail fetch [-a 계정]  # 메일 한 번 수집+분류 (서버가 떠 있으면 주기적으로 자동, ADR 0009)
uv run dpm mail classify [--all] # 바뀐 스레드만 규칙 분류 (--all: 처음부터, ADR 0010)
uv run pytest                     # 전체 테스트 (빠른 것만: -m "not slow")
uv run ruff check --fix ; uv run ruff format
uv run mypy src
uv run lint-imports               # 계층 의존 규칙 검사 (import-linter)
uv run alembic revision --autogenerate -m "설명" ; uv run alembic upgrade head
```

## 아키텍처 규칙 (반드시 지킬 것)

패키지는 `src/dpm/`. 의존 방향은 **바깥 → 안쪽**으로만 흐른다.

```
web / cli / worker  →  services  →  domain
                           ↓
                         ports (Protocol)  ←  adapters (구현)
bootstrap.py 만 adapters 를 생성해 services 에 주입한다 (composition root)
```

- `domain/`: 순수 로직·엔티티(dataclass). **외부 라이브러리·I/O·DB·시간 직접 호출 금지**(시간은 `Clock` 주입)
- `ports/`: `typing.Protocol` 인터페이스 (MailSource, LLMClient, CalendarClient, SecretStore, 각 Repository)
- `adapters/`: 포트 구현. SQLAlchemy 모델은 `adapters/db/` 밖으로 내보내지 않는다(리포지토리가 domain 객체로 변환)
- `services/`: 유스케이스. 트랜잭션 경계는 서비스 메서드 1개 = Unit of Work 1개
- `web/`: FastAPI 라우터 + Jinja2/HTMX 템플릿. **업무 로직을 라우터·템플릿·JS에 두지 않는다**
- 새 외부 연동은 "포트 추가 → 어댑터 구현 → bootstrap 등록" 순서. 서비스가 어댑터를 직접 import 하면 안 된다
- 규칙 위반은 `lint-imports`가 잡는다. 규칙을 바꿔야 하면 ADR을 먼저 쓴다

## 코딩 규칙

- Python ≥ 3.12, 모든 공개 함수에 타입 힌트, `mypy --strict` 통과 (`adapters/`의 서드파티 경계만 예외 허용)
- 파일 400줄·함수 50줄을 넘기면 분리를 먼저 검토
- 설정은 `dpm.core.config.Settings`(pydantic-settings) 하나로만 읽는다. 모듈별 설정 파서 금지
- 경로는 `platformdirs` 또는 설정값에서 얻는다. **`D:\...` 같은 절대경로 하드코딩 금지**
- 예외는 `dpm.core.errors`의 도메인 예외로 감싸서 올린다. 어댑터의 라이브러리 예외를 서비스 밖으로 흘리지 않는다
- 로그는 `logging` + 구조화 필드. 주기 작업의 성공·실패는 `job_runs` 테이블에도 기록(화면 표시용)
- 주석·docstring·커밋 메시지는 한국어. 커밋 형식: `<type>(<scope>): 요약` (type = feat|fix|refactor|test|docs|chore)

## 테스트 규칙

- 기능 추가 시 테스트를 함께 작성. 위치: `tests/unit`(domain·services, 가짜 포트), `tests/integration`(임시 SQLite, 가짜 IMAP), `tests/e2e`(FastAPI TestClient)
- 외부 서비스(IMAP·Google·LLM)는 실제로 호출하지 않는다. `tests/fakes/`의 가짜 구현을 쓴다
- 스키마 변경은 반드시 Alembic 마이그레이션 + 마이그레이션 테스트

## 데이터·보안 원칙

1. 모든 데이터는 프로젝트 하나에 연결된다 (미분류는 `project_id = NULL`로 명시)
2. **규칙 우선, AI 보조, 사람이 확정.** AI 결과는 바로 반영하지 않고 `suggestions`(AI 제안함)에 넣는다. 수동 지정이 항상 이긴다
3. 메일 원문 본문은 DB에 저장하지 않는다 (요약·할 일·메타데이터·인용 헤더만). 원문 보관은 설정으로 켤 때만 로컬 경로에
4. 비밀값(IMAP 비밀번호, API 키, OAuth 토큰)은 `keyring`에만. 설정 파일·DB·로그·Git에 넣지 않는다
5. 서버는 `127.0.0.1`에만 바인딩, Host/Origin 검사, 변경 요청은 CSRF 토큰
6. 메일함은 읽기 전용으로 연다. 삭제는 soft delete, 대량 삭제(10건 이상 그리고 절반 이상)는 막고 경고

## 작업 방식

- 작업 시작 전 `docs/ROADMAP.md`에서 해당 항목 확인, 끝나면 체크하고 날짜 기록
- 설계를 바꾸는 결정은 `docs/adr/NNNN-제목.md`로 남긴다
- 하지 말 것: `data/`·비밀값 커밋, 확인 없이 의존성 추가(추가 시 ADR 또는 PR 설명에 이유)

## 기존 시스템과의 분리 (ADR 0004)

`D:\Dev\workspace_dashboard`는 **참고만** 한다. 새 프로젝트는 기존 시스템 없이 설치·실행·테스트되어야 한다.
- 허용: 기존 코드·문서를 **읽고** 동작과 엣지 케이스(한글 인코딩, IMAP 폴더명, 분류 점수 방식 등)를 이해하는 것
- 금지: 기존 폴더 수정, 기존 모듈 import·`sys.path` 추가, 기존 코드 복사·붙여넣기, 기존 DB·`projects.yaml`·메일 md·비밀값 파일 읽기, 기존 경로·포트·파일 형식에 의존하는 코드나 설정 기본값
- 기존 로직이 필요하면: 동작을 요약해 이 프로젝트의 테스트로 먼저 적고, 새 구조에 맞게 새로 작성한다
- 데이터는 새로 등록한다. 기존 데이터를 옮기는 기능은 만들지 않는다
