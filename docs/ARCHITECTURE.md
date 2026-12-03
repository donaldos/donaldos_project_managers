# ARCHITECTURE

> 작성: 2026-12-03 · 결정 근거는 `docs/adr/` 참조

## 1. 목표와 제약

- 1인 로컬 도구. 서버는 `127.0.0.1`에서만 동작
- 설치형 패키지: `uv tool install` / `pip install` 후 `dpm init` → `dpm serve`
- **다른 사람은 `config.toml` 하나만 바꿔 사용** — 개인 정보·경로·계정은 전부 설정 또는 keyring에
- 프론트 빌드 도구(Node) 없이 동작 — 템플릿·정적 파일이 wheel에 포함

## 2. 기술 스택

| 영역 | 선택 |
|---|---|
| 언어·패키징 | Python ≥ 3.12, uv, hatchling, src 레이아웃 |
| 웹 | FastAPI + uvicorn, Jinja2 + HTMX (+ 최소한의 바닐라 JS) |
| DB | SQLite(WAL) + SQLAlchemy 2.0 + Alembic |
| 설정 | pydantic-settings (TOML) + platformdirs |
| 비밀값 | keyring (Windows 자격 증명 관리자) |
| CLI | Typer |
| 주기 작업 | APScheduler (서버 프로세스 안) |
| 외부 HTTP | httpx |
| AI | anthropic SDK (선택 설치 `dpm[ai]`), Claude CLI 대체 경로 |
| 품질 | ruff, mypy, pytest, import-linter, pre-commit |

## 3. 계층 구조

```
src/dpm/
├── core/            # config(Settings), errors, logging, clock, ids
├── domain/          # 엔티티(dataclass) + 순수 로직
│   ├── projects.py      contacts.py      mail.py       issues.py
│   ├── todos.py         schedules.py     suggestions.py
│   ├── classification/  # 규칙 점수 분류기, 스레드 전파
│   └── threading.py     # 메일 스레드 묶기
├── ports/           # Protocol: MailSource, LLMClient, CalendarClient, Notifier,
│                    #           SecretStore, Clock, *Repository, UnitOfWork
├── adapters/
│   ├── db/          # SQLAlchemy 모델·리포지토리·UoW, alembic/
│   ├── mail/        # imap.py, gmail.py
│   ├── llm/         # anthropic_api.py, claude_cli.py, fake.py
│   ├── calendar/    # google.py
│   ├── notify/      # slack.py
│   └── secrets/     # keyring_store.py
├── services/        # 유스케이스: projects, contacts, mail_ingest, classification,
│                    #   issues, todos, schedules, suggestions, reports, backup
├── web/             # app.py(팩토리), routers/, templates/, static/, security.py
├── worker/          # scheduler.py, jobs.py (수집·동기화·백업)
├── cli/             # Typer 명령 (secret, init, serve, doctor, migrate, backup, restore)
│                    #   서비스는 ctx.obj(AppServices)로 받음
└── bootstrap.py     # composition root + 콘솔 진입점 `dpm` (ADR 0005)
```

**의존 규칙** (import-linter로 강제)

```
web, cli, worker → services → domain
services → ports ← adapters
bootstrap → 전부 (조립만)
domain → (아무것도 의존하지 않음)
```

## 4. 데이터 모델 (초안)

| 테이블 | 핵심 컬럼 | 비고 |
|---|---|---|
| `projects` | id(UUID), code, name, org_id, type, status, priority, start/end, archived_at | 코드 변경 자유 |
| `project_profiles` | project_id, domains, keywords, title_patterns, excludes, weights | 분류 규칙 입력 |
| `organizations` | id, name, domains | |
| `contacts` | id, name, org_id, title, note | |
| `contact_emails` | contact_id, email | 1:N |
| `project_members` | project_id, contact_id, role | |
| `mail_accounts` | id, kind(imap/gmail), host, user, folders, last_uid | 비밀번호는 keyring |
| `mails` | id, account_id, message_id, thread_id, direction(in/out), from, to, cc, sent_at, subject, summary, notes, deleted_at | 본문 미저장 |
| `mail_threads` | id, subject_key, last_at | |
| `mail_project_links` | mail_id, project_id, source(rule/ai/manual), score, reason | 수동이 우선 |
| `issues` | id, project_id, title, body, severity, status, assignee_id, due, resolved_at | |
| `issue_events` | issue_id, action, field, old, new, at | 변경 이력 |
| `issue_mails` | issue_id, mail_id | 근거·타임라인 |
| `todos` | id, project_id, title, source(mail/issue/manual), source_id, owner(me/other), contact_id, due, priority, status, sort | |
| `schedules` | id, project_id, title, date, start/end, kind, done, gcal_event_id, gcal_hash | |
| `suggestions` | id, kind(classify/issue/todo/schedule/contact), target, payload(JSON), evidence_mail_ids, confidence, status(pending/accepted/edited/dismissed), input_hash | AI 제안함 |
| `job_runs` | id, job, started_at, finished_at, ok, summary, error | 실패 화면 표시 |
| `audit_log` | entity, entity_id, action, diff, at | |
| `app_meta` | key, value | |

## 5. 주요 흐름

**메일 수집** (worker, 계정별 N분)
```
MailSource.fetch_since(cursor) → 파싱·중복 제거·스레드 묶기
 → LLMClient 요약(캐시·상한) → mails 저장
 → 규칙 분류 → mail_project_links(rule)
 → 미분류·저신뢰 → suggestions(classify)
 → 할 일 → suggestions(todo) / 이슈 신호 → suggestions(issue)
 → job_runs 기록
```

**AI 제안함** (ADR 0003): 모든 AI 결과는 `suggestions`로만 들어온다. 사람이 승인·수정·무시하면 해당 서비스(issues/todos/…)가 실제 레코드를 만든다. 승인·무시 기록은 분류 평가 정답셋으로 쓴다.

## 6. 설정 (`config.toml` 예시)

```toml
[me]
name = "홍길동"
emails = ["me@company.com", "me.alias@company.com"]

[server]
port = 8765

[paths]                      # 비우면 platformdirs 기본값
data_dir = ""
backup_dir = ""

[[mail.accounts]]
name = "회사"
kind = "imap"
host = "imap.example.com"
user = "me@company.com"
folders = { inbox = "INBOX", sent = "auto" }
interval_min = 10            # 비밀번호는 `dpm secret set mail:회사`

[ai]
enabled = true
provider = "anthropic"       # anthropic | claude_cli | none
model_fast = "claude-haiku-4-5"
send_body = true             # false면 제목·메타만 전송
daily_budget_usd = 1.0

[calendar]
enabled = false

[notify.slack]
enabled = false
```
