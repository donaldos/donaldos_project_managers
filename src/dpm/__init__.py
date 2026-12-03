"""DPM — 개인용 업무 프로젝트 관리 도구."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("dpm")
except PackageNotFoundError:  # 설치되지 않은 소스 트리에서 실행할 때
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
