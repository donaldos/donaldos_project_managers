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
| 외부 HTTP | httpx2 (httpx 후속, 테스트 클라이언트도 이것을 씀) |
| AI | anthropic SDK (선택 설치 `dpm[ai]`), Claude CLI 대체 경로 |
| 품질 | ruff, mypy, pytest, import-linter, pre-commit |

## 3. 계층 구조

```
src/dpm/
├── core/            # config(Settings), errors, logging, clock, ids
├── domain/          # 엔티티(dataclass) + 순수 로직, 검증 예외(errors.py)
│   ├── audit.py         # 변경 이력 공통 규칙 (Auditable, field_diff)
│   ├── organizations.py projects.py      contacts.py   mail.py   issues.py
│   ├── todos.py         schedules.py     suggestions.py
│   ├── classification.py # 규칙 점수 분류기, 스레드 전파 (ADR 0010)
│   └── threading.py     # 메일 스레드 묶기
├── ports/           # Protocol: MailSource, LLMClient, CalendarClient, Notifier,
│                    #           SecretStore, Clock, *Repository, UnitOfWork
├── adapters/
│   ├── db/          # SQLAlchemy 모델·리포지토리·UoW, alembic/
│   ├── mail/        # eml_dir.py·headers.py·attachments.py·body.py(✔ ADR 0009), imap_source·imap_client·imap_proto.py(✔ ADR 0011), gmail.py(후순위)
│   ├── llm/         # anthropic_api.py, claude_cli.py, fake.py
│   ├── calendar/    # ical.py·recurrence.py·ical_source.py(✔ 읽기, ADR 0012), google.py(쓰기, 5-2)
│   ├── notify/      # slack.py
│   └── secrets/     # keyring_store.py
├── services/        # 유스케이스: audit, organizations, projects, contacts, mail_ingest, mail_query, mail_classify,
│                    #   classification, issues, todos, schedules, suggestions, reports, backup
├── web/             # app.py(팩토리), routers/, templates/, static/, security.py
├── worker/          # scheduler.py, jobs.py (수집·동기화·백업)
├── cli/             # Typer 명령 (secret, init, serve, doctor, migrate, backup, restore, export, import, mail fetch, mail classify)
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

## 4. 데이터 모델

✔ = 구현됨(마이그레이션 있음), 나머지는 초안. 엔티티 테이블 공통: `id`(UUID 문자열), `archived_at`(보관 = soft delete), `created_at`·`updated_at`(UTC).

| 테이블 | 핵심 컬럼 | 비고 |
|---|---|---|
| `projects` ✔ | id, code(UNIQUE NOCASE), name, org_id(FK RESTRICT), type, status, priority, start_date/end_date, description, notion_url, sort_order, archived_at | 코드 변경 자유 · status/priority 는 CHECK (값은 domain enum) · notion_url 은 Notion https 주소만(domain 검증, 0006) |
| `project_traits` ✔ | id, project_id(FK CASCADE), kind(domain/keyword/subject/exclude/folder), value(NOCASE), added_at · UNIQUE(project_id, kind, value) | 분류 규칙 입력 · 이력 entity=project_traits(diff 는 종류별 목록 전후) · 가중치는 2-4 설정 |
| `organizations` ✔ | id, name(UNIQUE NOCASE), kind(internal/customer/partner/other), note, archived_at | |
| `organization_domains` ✔ | domain(PK), org_id(FK CASCADE), position | 도메인 하나 = 조직 하나 |
| `contacts` ✔ | id, name(NOCASE, 동명이인 허용), org_id(FK RESTRICT), title, phone, note, archived_at | 소속 구분은 조직의 kind |
| `contact_emails` ✔ | email(PK, 소문자), contact_id(FK CASCADE), position(0 = 대표) | 주소 하나 = 담당자 하나 |
| `project_members` ✔ | project_id(FK CASCADE), contact_id(FK RESTRICT), role(pm/internal/customer/partner), added_at · PK(project_id, contact_id) | 이력 entity=project_member, entity_id=프로젝트 id |
| `mail_accounts` ✔ | name(PK, 설정의 계정 이름), cursor(소스별 이어받기 위치, 불투명 문자열), first_fetch_at, last_fetch_at | 계정 정의는 설정 파일, DB 는 수집 상태만 · 비밀번호는 keyring |
| `mails` ✔ | id, account, source_ref(원문 위치: eml_dir 은 상대 경로, imap 은 `폴더/UIDVALIDITY-UID`), folder(inbox/sent), direction(in/out), message_id(UNIQUE), thread_id(FK RESTRICT), subject, from_email·from_name, to_addrs·cc_addrs(JSON), sent_at, in_reply_to, references(JSON), size, attachments(JSON 메타), fetched_at, deleted_at | 본문 미저장 (원문은 소스에, ADR 0009) · 요약·메모 열은 2-3 에서 |
| `mail_threads` ✔ | id, subject_key, first_at, last_at, mail_count | 묶는 규칙은 `domain/threading.py` |
| `thread_classifications` ✔ | thread_id(PK, FK CASCADE), category(work/note/ad/other), project_id(FK SET NULL), verdict(manual/rule/thread/ambiguous/none), rules_hash, mail_count, classified_at | 규칙 분류 결과 (ADR 0010) · 지문·메일 수가 바뀌면 다시 분류 |
| `mail_classifications` ✔ | mail_id(PK, FK CASCADE), category, project_id(FK SET NULL), verdict, score, candidates(JSON: 프로젝트·점수·이유), classified_at | 메일마다 근거 |
| `thread_assignments` ✔ | thread_id(PK, FK CASCADE), project_id(FK CASCADE, NULL = 업무 아님), assigned_at | 사람의 지정 (2-7) · 규칙보다 항상 우선 · 전부 다시 분류해도 남음 |
| `mail_handling` ✔ | mail_id(PK, FK CASCADE, 받은 메일만), status(waiting/reviewing/done), method(mail_reply/portal_reply/call_meeting/no_action/other, 완료일 때만), note, updated_at | 처리 기록 (ADR 0013) · 기록 없는 받은 메일은 뒤에 내가 답하지 않았으면 응답 대기 · 스레드 상태는 메일 상태를 모음 · 이력은 audit_log(`mail_handling`) |
| `mail_digests` ✔ | mail_id(PK, FK CASCADE, 받은 메일만), data(JSON: headline·summary·requests·responses·todos·cautions), model, prompt_version, input_hash, used_body, created_at | AI 정리 (ADR 0014) · 본문은 저장하지 않음 · 입력 해시가 같으면 다시 부르지 않음 |
| `ai_usage` ✔ | id, at, feature, model, input_tokens, output_tokens, cost_usd | AI 호출 사용량·추정 비용 — 하루 예산(`[ai] daily_budget_usd`) 계산. 메일을 지워도 남김 |
| `issues` | id, project_id, title, body, severity, status, assignee_id, due, resolved_at | |
| `issue_events` | issue_id, action, field, old, new, at | 변경 이력 |
| `issue_mails` | issue_id, mail_id | 근거·타임라인 |
| `todos` ✔ | id, title, owner(me/other), status(open/done/dropped), priority(high/medium/low), project_id(FK SET NULL), due, source(mail/manual), mail_id(FK SET NULL), note, created_at, updated_at, closed_at | 4-1 (ADR 0015) · 이력은 audit_log(`todo`) · 삭제 없음(취소) · 이슈 출처·정렬은 나중에 |
| `schedules` | id, project_id, title, date, start/end, kind, done, gcal_event_id, gcal_hash | |
| `suggestions` ✔ | id, kind(지금은 todo), mail_id(근거, FK CASCADE), key(UNIQUE — 종류+메일+내용 해시), payload(JSON), status(pending/accepted/edited/dismissed), created_at, decided_at, result_id | AI 제안함 (ADR 0003·0015) · 다시 정리하면 pending 만 바꿈 · 분류·이슈·일정·연락처는 kind 를 더해서 |
| `job_runs` ✔ | id, job, started_at, finished_at, ok(실행 중 NULL), summary, error | 실패 화면 표시 |
| `audit_log` ✔ | id, entity, entity_id, action, diff(JSON `{필드: [이전, 이후]}`), at | 모든 엔티티 공통 (7장) |
| `app_meta` ✔ | key, value | `profile` 키 = 내 프로필 JSON(이름·내 주소들·서명, ADR 0006) |

## 5. 주요 흐름

**메일 수집** (worker, 계정별 N분)
```
MailSource.fetch(cursor, not_before) → 헤더(RawMail) → 중복 제거·스레드 묶기 → mails 저장
 → 규칙 분류(바뀐 스레드만) → thread_/mail_classifications (ADR 0010)
 → [digest_auto] 처리함의 정리 안 된 메일 N통 → LLMClient 정리(캐시·하루 예산) → mail_digests
     → 할 일 후보 → suggestions(todo) (ADR 0014·0015·0016)
 → (예정) 미분류·저신뢰 → suggestions(classify) / 이슈 신호 → suggestions(issue)
 → job_runs 기록
```

**메일 처리함** (ADR 0016): `/inbox` 는 업무 스레드의 받은 메일 중 응답 대기·검토 중을 카드로 모은다(새 테이블 없음).
카드 한 장에서 정리 읽기 → 할 일 등록(제안 승인) → 처리 기록(완료면 빠짐)·프로젝트 지정(업무 아님이면 빠짐).

**AI 제안함** (ADR 0003): 모든 AI 결과는 `suggestions`로만 들어온다. 사람이 승인·수정·무시하면 해당 서비스(issues/todos/…)가 실제 레코드를 만든다. 승인·무시 기록은 분류 평가 정답셋으로 쓴다.

## 6. 설정 (`config.toml` 예시)

```toml
[me]
name = "홍길동"
emails = ["me@company.com", "me.alias@company.com"]

[server]
port = 8790

[paths]                      # 비우면 platformdirs 기본값
data_dir = ""
backup_dir = ""

[[mail.accounts]]
name = "회사"
kind = "eml_dir"             # eml 폴더 읽기 (ADR 0009) · imap 은 host·user + keyring 비밀번호 (ADR 0011)
path = 'D:\MailBackup'       # 그 아래 받은·보낸 폴더만 읽음
folders = { inbox = "INBOX", sent = "auto" }
interval_min = 10
initial_days = 30            # 첫 수집 기간(일, 메일 날짜 기준), 그 뒤로는 이어받기

[mail.classifier]            # 규칙 분류 가중치 (ADR 0008·0010), 적지 않으면 기본값
subject_pattern = 3.0
domain = 3.0
keyword_subject = 2.0
keyword_body = 0.5
participant = 1.0
folder = 3.0
exclude = 2.0
min_score = 3.0
min_margin = 1.5

[ai]
enabled = true
provider = "anthropic"       # anthropic | claude_cli | none
model_fast = "claude-haiku-4-5"
send_body = false            # true면 메일 본문도 AI로 전송 (기본: 제목·메타만, ADR 0008)
daily_budget_usd = 1.0

[calendar]
enabled = false

[notify.slack]
enabled = false
```

## 7. CRUD 기능 추가 절차

1단계 조직·프로젝트(`organizations`, `projects`)가 기준 구현이다. 담당자 등 새 엔티티는 같은 순서·같은 모양으로 만든다.

| 순서 | 위치 | 만들 것 | 기준 예 |
|---|---|---|---|
| 1 | `domain/<엔티티>.py` | `XxxDraft`(입력 그대로의 문자열) → `validate()` → `XxxFields`(검증·정규화된 값) / 엔티티(frozen dataclass): `create`·`edit`·`archive`·`restore`·`check_deletable` / `AUDIT_ENTITY` + `audit_fields()` / 상태·구분 값은 `StrEnum` + `label` | `domain/projects.py` |
| 2 | `ports/repositories.py`, `ports/uow.py` | `XxxRepository` Protocol (`add`·`update`·`delete`·`get`·`find(archived=)` + 필요한 조회), UoW 에 속성 추가 | `ProjectRepository` |
| 3 | `adapters/db/` | 모델(`models.py`), 마이그레이션(`alembic/versions/NNNN_*.py`), `SqlXxxRepository`(행 ↔ 엔티티 변환), UoW 등록 | `SqlProjectRepository` |
| 4 | `services/<엔티티>.py` | 서비스 메서드 1개 = UoW 1개. 유일성·참조 검사, 변경마다 `record_change(...)` | `services/projects.py` |
| 5 | `bootstrap.py`, `web/app.py` | `Container` 에 서비스 생성 메서드, `WebServices` Protocol 에 추가 | `Container.projects()` |
| 6 | `web/routers/`, `web/templates/<엔티티>/` | 목록·새로·상세(이력)·수정·보관·복원·삭제 확인 라우트, `_form.html` 조각 | `routers/projects.py` |
| 7 | `tests/` | domain 단위, 서비스 단위(`tests/fakes/uow.py` 에 메모리 리포지토리 추가), Sql 통합, 마이그레이션, e2e 흐름 | `test_project_service.py` 등 |

**지켜야 할 규칙**

- **ID 와 표시값 분리**: 연결은 항상 UUID `id`. 사람이 보는 코드·이름은 바꿀 수 있고, 유일해야 하면 `UNIQUE` + `COLLATE NOCASE` 와 서비스 검사를 둘 다 둔다 (서비스 검사는 폼에 필드 오류로 보여 주기 위함).
- **오류**: 입력 문제는 `domain.errors.InvalidInputError({필드: 메시지})`, 상태 문제는 `InvalidStateError`, 없음은 `core.errors.NotFoundError`(웹 404), 다른 데이터와 충돌은 `ConflictError`. 메시지는 사용자에게 그대로 보여 줄 한국어.
- **변경 이력**: 생성·수정·보관·복원·삭제를 변경과 **같은 UoW** 에서 `services.audit.record_change` 로 기록한다. 바뀐 것이 없는 수정은 저장도 기록도 하지 않는다. 화면 배치값(정렬 순서 등)은 `audit_fields()` 에서 뺀다. 새 엔티티는 `web/present.py` 의 `ENTITY_LABELS`·`ENTITY_URLS`·`FIELD_LABELS` 에 이름을 추가한다.
- **하위 항목(예: 프로젝트 멤버)**: 독립 화면 없이 상위 상세 화면 안의 영역(`#members`)을 HTMX 로 다시 그린다. 이력은 상위 id 로 묶고(`Auditable.id` = 상위 id), 상세 화면은 `AuditService.history_of(id, [상위, 하위])` 로 합쳐 보여 준다 — `domain/members.py`·`routers/members.py` 참고. 항목이 많고 한 번에 여러 개를 바꾸는 하위 목록(예: 프로젝트 특성)은 목록 전체를 하나의 Auditable 로 보고 변경 1회 = 이력 1건(`{종류: [이전 목록, 이후 목록]}`)으로 남긴다 — `domain/traits.py` 참고.
- **삭제**: 기본은 보관(soft delete). 완전 삭제는 보관된 항목만, 이름·코드를 직접 입력해 확인(`check_deletable`)하고, 다른 데이터가 참조하면 `ConflictError`. 삭제 이력에는 마지막 값이 남는다.
- **웹**: 폼은 HTMX(`hx-post`)로 보낸다 — CSRF 헤더가 자동으로 붙는다. 검증 실패 → 폼 조각(`_form.html`)을 오류와 함께 다시 그림, 성공 → `HX-Redirect`, 버튼 동작 실패 → `deps.flash()`(#flash 영역). 라우터에는 서비스 호출과 템플릿 연결만 둔다.
- **폼 읽기**: `deps.FormData` 의존성 사용 (urlencoded, 표준 라이브러리 파싱 — python-multipart 없음).
