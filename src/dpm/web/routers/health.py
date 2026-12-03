"""상태 확인."""

from fastapi import APIRouter

from dpm import __version__
from dpm.core.config import APP_NAME

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    # "app" 으로 같은 포트를 쓰는 다른 프로그램과 구분한다 (adapters.system.probe_port)
    return {"app": APP_NAME, "status": "ok", "version": __version__}
