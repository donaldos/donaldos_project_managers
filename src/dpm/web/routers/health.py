"""상태 확인."""

from fastapi import APIRouter

from dpm import __version__

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
