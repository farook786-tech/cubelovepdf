from fastapi import APIRouter, Request, Response

from app.config import settings
from app.security import get_or_create_session_token

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/session")
def session_info(request: Request, response: Response) -> dict[str, int]:
    get_or_create_session_token(request, response)
    return {
        "max_file_size_mb": settings.MAX_FILE_SIZE_MB,
        "retention_days": settings.FILE_RETENTION_DAYS,
    }
