# LEGACY_REFERENCE — 기존 시스템 참고 안내

> 기존 `D:\Dev\workspace_dashboard`는 **별개 시스템**이다(ADR 0004). 이 문서는 "어떤 기능을 만들 때 기존 시스템의 어디를 읽어 보면 도움이 되는지"만 안내한다.
> 코드 복사·import, 기존 데이터·설정·비밀값 파일 읽기는 하지 않는다. 읽은 내용은 이해한 뒤 이 프로젝트의 구조와 테스트로 새로 작성한다.

## 기능별 참고 위치

| 새 기능 (ROADMAP) | 기존 시스템에서 읽어 볼 곳 | 참고할 점 |
|---|---|---|
| 0-5 웹 보안 | `scripts/build_dashboard.py`의 Host/Origin 검사 | 로컬 서버 보호 방식 (새 쪽은 CSRF 추가) |
| 0-4 DB 마이그레이션 | `scripts/db.py` | 변경 전 스냅샷, soft delete, 동시 수정 충돌 감지 아이디어 |
| 1-4 프로젝트 관리 | `config/projects.yaml` **구조만**, 개발계획 문서 4.6절 | 상태·중요도 체계, ID 변경 시 연쇄 문제(새 쪽은 UUID로 해결) |
| 2-1·2-2 IMAP 수집 | `scripts/collect_outlook.py` | 한글 코덱 처리, UTF-7 폴더명, 보낸편지함 자동 탐지, 이어받기·빠짐 방지 |
| 2-2 스레드 묶기 | `scripts/ingest_mail_summaries.py` (`thread_key`, `quoted_headers`) | 제목 정규화 방식, 인용 헤더로 회신 감지 |
| 2-3 요약 | `scripts/summarize_local.py` | 요약 출력 필드(요약·할 일·마감·유의 사항) |
| 2-4 규칙 분류 | `dashboard/project_dashboard.html`의 분류 JS | 점수 가중치, 영문 단어 경계, 스레드 전파, 업무/메모/광고 구분 |
| 2-6 AI 분류 | `scripts/ai_classify.py` | 구조화 출력 스키마, 입력 해시 캐시, 공급자 분기(새 쪽은 LLMClient 구현체로) |
| 3-3·5-3 AI 등록 제안 | `scripts/ai_propose.py` | 제안 스키마, 신호 있는 메일만 고르는 기준, 중복 판정 |
| 6-3 주간보고 | `scripts/ai_report.py` | 기간별 자료 모으기, 보고서 구성 |
| 5-2 캘린더 | `scripts/gcal.py` | OAuth PKCE(데스크톱), 전용 캘린더, 본문 해시로 변경 감지 |
| 8-1 백업 | `scripts/backup.py` | 7일+4주 보관, 무결성 검사, 복원 절차 |
| 테스트 설계 | `tests/*` | 가짜 IMAP·가짜 캘린더 API 구성, 엣지 케이스 목록 |

## 기존 시스템에서 겪은 문제 (새 설계에서 피할 것)

- 업무 로직(분류·YAML 파싱)이 브라우저에 있어 서버에서 평가·테스트 불가
- 설정 원본 이중화(YAML + DB), 문자열 프로젝트 ID 변경 시 연결 깨짐
- 모듈마다 설정을 따로 읽고, `D:\Workspace` 경로가 코드에 하드코딩
- 서버·라우팅·감시·프로세스 관리가 한 파일에 몰림
- 비밀값 평문 저장, 수집 실패가 로그에만 남음, 메일 폴더가 비어 보이면 대량 삭제되는 위험
