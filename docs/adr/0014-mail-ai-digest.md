# ADR 0014 — Claude 로 받은 메일 정리 (요약·요청사항·대응방안)

- 상태: 채택 · 날짜: 2026-12-09
- 관련: ADR 0003(AI 제안함), ADR 0008(본문 비전송 기본값, Anthropic API), ADR 0013(메일 단위 처리), ROADMAP 2-3

## 배경
메일을 읽고 처리 상태를 남기려면(ADR 0013), 먼저 "무엇을 요청받았고 어떻게 대응할지"를 빨리 파악해야 한다.
기존 시스템은 수집할 때 외부 요약 서버가 Claude 로 요약을 만들었다(LEGACY_REFERENCE "AI 기능 — 기존 방식").
그 방식에서 얻은 것과 남은 문제는 다음과 같다.
- 얻은 것: 요약 필드 구성, 입력 해시 캐시, 받은 메일만 요약하는 비용 규칙
- 남은 문제: 원문이 동기화 폴더에 남음, 보안 정책 미확인, 같은 메일을 두 번 요약, 비용 상한 없음

## 사용자 결정 (2026-12-09)
1. 공식 `anthropic` Python SDK 를 의존성으로 추가한다 (ADR 0008 에서 미뤄 둔 결정).
   - 이유: 재시도·타임아웃·구조화 출력·타입 있는 예외를 SDK 가 제공한다.
   - SDK 는 `adapters/ai` 밖에서 import 하지 않는다 (import-linter 규칙 추가).
2. 기본 모델은 `claude-sonnet-5-5` 로 한다 (`[ai] model_digest`). 기존 시스템이 요약에 쓰던 등급이다.
3. 지금 계정(Gmail IMAP, 업무 라벨)은 **본문을 보낸다** — 요약하려면 본문이 필요하다.
   - `[ai] send_body = true` 로 켠다. 기본값은 여전히 false 다 (ADR 0008).
   - 이 라벨의 메일은 회사 업무 메일이라 본문이 Anthropic API 로 나간다. 사내 보안 정책 확인(8-5)은 여전히 남은 일이다.

## 결정
1. **단위는 받은 메일 하나.** 처리 기록(ADR 0013)과 같은 단위다. 보낸 메일은 정리하지 않는다. 스레드 전체 요약은 6-3 에서 다룬다.
2. **출력 필드(구조화 출력 `output_config.format`, JSON 스키마)**
   - `headline`: 한 줄 요약 · `summary`: 2~4문장
   - `requests[]`: 요청사항 — `who`, `what`, `due`
   - `responses[]`: 대응방안 1~3가지 (구체적인 행동)
   - `todos[]`: 할 일 후보 — `owner`(me/other/unknown), `text`, `due`
   - `cautions[]`: 유의 사항
   - 기한은 메일 날짜(이 PC 시간대, 요일 포함)를 기준으로 모델이 계산한다. 서버가 `YYYY-MM-DD` 인지, 있는 날짜인지 다시 검사하고 아니면 비운다.
   - 글 길이(항목당 1,000자)와 목록 개수(10개)를 서버에서 자른다.
3. **보내는 것**
   - 항상 보낸다: 나(이름·주소), 메일 날짜, 제목, 보낸/받는/참조 사람, 첨부 이름(본문 그림 제외)
   - `send_body = true` 면 본문도 보낸다. 본문은 원문에서 그때 읽고 저장하지 않는다.
     - 새로 쓴 부분은 최대 12,000자까지, 인용된 이전 메일은 `[이전 메일 인용 — 참고용]` 으로 4,000자까지 보낸다.
     - 본문과 인용을 나누는 방법은 domain/mail_body.py 의 나누기를 다시 쓴다.
   - 계정별로 막을 수 있게 `[[mail.accounts]] ai = false` 를 둔다(기본 true).
4. **저장: 결과만 `mail_digests`**
   - 열: mail_id(FK CASCADE), data(JSON), model(실제로 답한 모델), prompt_version, input_hash, used_body, created_at
   - `input_hash` = 보낸 글 + 설정 모델 + 프롬프트 버전. 같으면 다시 부르지 않는다. `다시 정리`(force)는 강제로 부른다.
5. **반영 규칙(원칙 2)**
   - 정리는 메일 카드에 "AI 정리" 표시를 붙여 보여 주기만 한다. 처리 상태·Todo 등 다른 레코드는 바꾸지 않는다.
   - **할 일 후보는 지금은 정리 안에 보여 주기만 한다.** `suggestions` 테이블(ADR 0003)이 아직 없기 때문이다. 제안함 연결은 4-2 에서 한다. → ADR 0015 (2026-12-10) 에서 연결함.
6. **실행: 메일 카드의 `AI 정리` 버튼으로만.** 수집 때 자동 정리(`digest_auto`)는 나중에 추가한다. 그때 회차당 최대 건수와 실패 규칙을 둔다.
7. **비용**
   - 응답의 토큰 수 × 모델 가격으로 추정 비용을 `ai_usage` 에 쌓는다.
   - 하루(이 PC 시간대 0시부터) 합계가 `daily_budget_usd`(기본 1달러) 이상이면 부르지 않고 알린다.
   - 응답 형식이 틀려 정리를 저장하지 못해도 비용은 기록한다. 모르는 모델은 비싼 가격으로 계산한다.
8. **구조와 호출 방식**
   - `LLMClient` 포트(ports/llm.py) → `AnthropicLLMClient`(adapters/ai) → bootstrap 이 `[ai] enabled = true` 이고 `provider = "anthropic"` 일 때 만든다.
   - 키는 keyring `anthropic` 에서 부를 때마다 읽는다. SDK 예외는 `AIError` 로 감싼다(메시지에 키·본문 없음).
   - 호출: Messages API, effort `medium`(상대 날짜 계산), max_tokens 16,000, SDK 재시도 2회, 시간 제한 180초.
   - 거절(refusal) 대비: server-side fallback(`server-side-fallback-2026-07-01`, `fallbacks: "default"`)을 켠다. 실제로 답한 모델은 `model` 에 남는다.
   - Claude 호출은 트랜잭션 밖에서 한다. 정리와 사용량은 한 트랜잭션에 저장한다.
   - 테스트는 `tests/fakes/llm.py` 의 가짜 LLM 만 쓴다.

## 결과
- 의존성 `anthropic`, 새 테이블 `mail_digests`·`ai_usage`(마이그레이션 0012)
- 설정 키 `[ai] model_digest`, `[[mail.accounts]] ai`
- 스레드 화면의 받은 메일 카드에 `AI 정리`/`다시 정리` 버튼과 정리 블록(요약·요청사항·대응방안·할 일 후보·유의 사항)이 생긴다.
  AI 가 꺼져 있거나 계정이 막혀 있으면 버튼 대신 안내를 보여 준다.
- 이후 AI 분류(2-6)·주간보고(6-3)는 원문 대신 이 정리본을 재료로 쓴다. 비용과 외부 전송이 함께 줄어든다.
- 남은 일: 할 일 후보 → 제안함(4-2), 자동 정리(`digest_auto`), 정리 품질 평가, 사내 보안 정책 확인(8-5)
