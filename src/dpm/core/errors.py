"""DPM 공통 예외.

어댑터·라이브러리 예외는 여기 정의한 예외로 감싸서 서비스 밖으로 올린다.
"""


class DpmError(Exception):
    """DPM 이 의도적으로 발생시키는 모든 예외의 기반."""


class ConfigError(DpmError):
    """설정 파일을 읽을 수 없거나 내용이 올바르지 않음."""


class ConfigNotFoundError(ConfigError):
    """설정 파일이 없음 — `dpm init` 으로 만들어야 한다."""
