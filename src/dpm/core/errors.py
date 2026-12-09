"""DPM 공통 예외.

어댑터·라이브러리 예외는 여기 정의한 예외로 감싸서 서비스 밖으로 올린다.
"""


class DpmError(Exception):
    """DPM 이 의도적으로 발생시키는 모든 예외의 기반."""


class ConfigError(DpmError):
    """설정 파일을 읽을 수 없거나 내용이 올바르지 않음."""


class ConfigNotFoundError(ConfigError):
    """설정 파일이 없음 — `dpm init` 으로 만들어야 한다."""


class SecretError(DpmError):
    """비밀값 관련 오류. 메시지에 비밀값 자체를 넣지 않는다."""


class InvalidSecretNameError(SecretError):
    """비밀값 이름 규칙 위반."""


class SecretStoreError(SecretError):
    """비밀값 저장소(keyring 등)를 쓸 수 없음."""


class DatabaseError(DpmError):
    """DB 읽기·쓰기 실패."""


class MigrationError(DatabaseError):
    """스키마 마이그레이션 또는 마이그레이션 전 스냅샷 실패. DB 는 바뀌지 않은 상태다."""


class MailSourceError(DpmError):
    """메일 소스(eml 폴더·IMAP 등)를 읽을 수 없음. 개별 메일 하나의 문제는 건너뛰고 보고한다."""


class CalendarError(DpmError):
    """캘린더를 읽을 수 없음. 메시지에 비공개 주소(비밀값)를 넣지 않는다."""


class AIError(DpmError):
    """AI(LLM) 호출 실패 — 키 없음·인증·요청 한도·연결·응답 형식.

    메시지에 키나 메일 본문을 넣지 않는다.
    """


class NotFoundError(DpmError):
    """요청한 항목이 없음 (이미 삭제됐거나 잘못된 id)."""


class ConflictError(DpmError):
    """다른 데이터와 충돌해 할 수 없음 (예: 프로젝트가 연결된 조직의 삭제)."""
