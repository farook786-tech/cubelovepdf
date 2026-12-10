import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.config import settings
from app.db import get_file_for_owner, insert_file
from app.rate_limit import limiter
from app.security import (
    ALLOWED_MIME_TYPES,
    detect_real_mime,
    require_session_token_hash,
    sanitize_filename,
    scan_for_malware,
    verify_csrf,
)
from app.workers.engines.edit_text import inspect_pdf_text
from app.workers.engines.pdf_core import DocumentProcessingError

router = APIRouter(prefix="/api/files", tags=["files"])

MIME_TO_EXT = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/x-icon": ".ico",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.ms-powerpoint": ".ppt",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/html": ".html",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/xml": ".xml",
    "application/rtf": ".rtf",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/gif": ".gif",
    "application/vnd.oasis.opendocument.text": ".odt",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
    "application/vnd.oasis.opendocument.presentation": ".odp",
    "application/epub+zip": ".epub",
    "application/vnd.rar": ".rar",
    "application/x-rar-compressed": ".rar",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
}


@router.post("/upload", dependencies=[Depends(verify_csrf)])
@limiter.limit(settings.RATE_LIMIT_UPLOADS)
async def upload_file(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
) -> dict:
    owner_hash = require_session_token_hash(request, response)
    display_name = sanitize_filename(file.filename or "document")

    chunks: list[bytes] = []
    total_size = 0
    max_bytes = settings.max_file_size_bytes

    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds the {settings.MAX_FILE_SIZE_MB} MB limit.",
            )
        chunks.append(chunk)

    if total_size == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")

    raw = b"".join(chunks)
    real_mime = detect_real_mime(raw, display_name)
    if real_mime not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported or unrecognized file type.",
        )

    file_id = uuid.uuid4().hex
    ext = MIME_TO_EXT.get(real_mime, ".bin")
    stored_name = f"{file_id}{ext}"
    dest = settings.uploads_dir / stored_name
    dest.write_bytes(raw)

    try:
        scan_for_malware(dest)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise

    record = insert_file(
        file_id=file_id,
        owner_token_hash=owner_hash,
        stored_name=stored_name,
        display_name=display_name,
        mime_type=real_mime,
        size_bytes=total_size,
        storage_kind="upload",
    )
    return record


def _resolve_owner_file(file_id: str, request: Request, response: Response) -> tuple[dict, Path]:
    owner_hash = require_session_token_hash(request, response)
    rec = get_file_for_owner(file_id, owner_hash)
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    folder = settings.uploads_dir if rec["storage_kind"] == "upload" else settings.results_dir
    path = folder / rec["stored_name"]
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    return rec, path


@router.get("/{file_id}/download")
def download_file(file_id: str, request: Request, response: Response) -> FileResponse:
    rec, path = _resolve_owner_file(file_id, request, response)
    return FileResponse(
        path=path,
        media_type=rec["mime_type"],
        filename=rec["display_name"],
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/{file_id}/preview")
def preview_file(file_id: str, request: Request, response: Response) -> FileResponse:
    rec, path = _resolve_owner_file(file_id, request, response)
    return FileResponse(
        path=path,
        media_type=rec["mime_type"],
        headers={
            "Content-Disposition": f'inline; filename="{rec["display_name"]}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{file_id}/text-blocks")
def get_pdf_text_blocks(file_id: str, request: Request, response: Response) -> dict:
    rec, path = _resolve_owner_file(file_id, request, response)
    if rec["mime_type"] != "application/pdf":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only PDF files are supported.")
    try:
        return inspect_pdf_text(path)
    except DocumentProcessingError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
