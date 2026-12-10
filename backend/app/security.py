import hashlib
import io
import logging
import re
import secrets
import zipfile
from pathlib import Path

import filetype
from fastapi import HTTPException, Request, Response, status

from app.config import settings

logger = logging.getLogger("cubelovepdf.security")

SESSION_COOKIE = "clpdf_session"
CSRF_COOKIE = "clpdf_csrf"

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/bmp",
    "image/tiff",
    "image/x-icon",
    "image/svg+xml",
    "image/avif",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "text/plain",
    "text/markdown",
    "text/html",
    "text/csv",
    "application/json",
    "application/xml",
    "application/rtf",
    "image/heic",
    "image/heif",
    "image/gif",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
    "application/vnd.oasis.opendocument.presentation",
    "application/epub+zip",
    "application/vnd.rar",
    "application/x-rar-compressed",
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/flac",
    "audio/x-flac",
    "audio/mp4",
    "audio/x-m4a",
}


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sanitize_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "document"
    return cleaned[:120]


def get_or_create_session_token(request: Request, response: Response) -> str:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) < 24:
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite="lax",
            max_age=settings.FILE_RETENTION_DAYS * 86400,
            path="/",
        )
    if not request.cookies.get(CSRF_COOKIE):
        csrf_val = secrets.token_urlsafe(24)
        response.set_cookie(
            key=CSRF_COOKIE,
            value=csrf_val,
            httponly=False,
            secure=settings.COOKIE_SECURE,
            samesite="lax",
            max_age=settings.FILE_RETENTION_DAYS * 86400,
            path="/",
        )
    return token


def require_session_token_hash(request: Request, response: Response) -> str:
    token = get_or_create_session_token(request, response)
    return hash_token(token)


def verify_csrf(request: Request) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    cookie_csrf = request.cookies.get(CSRF_COOKIE)
    header_csrf = request.headers.get("X-CSRF-Token")
    if not cookie_csrf or not header_csrf or not secrets.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed. Please refresh the page.",
        )


def detect_real_mime(data: bytes, filename: str = "") -> str:
    if data[:5] == b"%PDF-":
        return "application/pdf"
    if data[:5] == b"{\\rtf":
        return "application/rtf"
    kind = filetype.guess(data[:8192])
    if kind is not None:
        if kind.mime == "application/zip":
            office_mime = _detect_ooxml_mime(data)
            if office_mime:
                return office_mime
        if kind.mime in ALLOWED_MIME_TYPES:
            return kind.mime
        return kind.mime
    if data[:4] == b"PK\x03\x04":
        office_mime = _detect_ooxml_mime(data)
        if office_mime:
            return office_mime
    if data[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    # Reject obvious binary/executable headers before text fallback
    if b"\x00" not in data[:4096]:
        sample = data[:4096].decode("utf-8", errors="ignore").lstrip().lower()
        ext = Path(filename).suffix.lower() if filename else ""
        if "<svg" in sample:
            return "image/svg+xml"
        if sample.startswith("<!doctype html") or sample.startswith("<html"):
            return "text/html"
        if sample.startswith("<?xml"):
            return "application/xml"
        if ext == ".json" and (sample.startswith("{") or sample.startswith("[")):
            return "application/json"
        if ext == ".csv":
            return "text/csv"
        if ext in (".md", ".markdown"):
            return "text/markdown"
        if ext == ".html" or ext == ".htm":
            return "text/html"
        if ext == ".xml":
            return "application/xml"
        if ext == ".txt":
            return "text/plain"
    return "application/octet-stream"


def _detect_ooxml_mime(data: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names:
                return None
            if any(n.startswith("word/") for n in names):
                return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if any(n.startswith("xl/") for n in names):
                return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if any(n.startswith("ppt/") for n in names):
                return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            if "mimetype" in names:
                mt = zf.read("mimetype").decode("utf-8", errors="ignore").strip()
                if mt in ALLOWED_MIME_TYPES:
                    return mt
    except zipfile.BadZipFile:
        return None
    return None


def scan_for_malware(file_path: Path) -> None:
    if not settings.CLAMAV_ENABLED:
        return
    try:
        import clamd

        cd = clamd.ClamdNetworkSocket(host=settings.CLAMAV_HOST, port=settings.CLAMAV_PORT, timeout=30)
        with open(file_path, "rb") as f:
            result = cd.instream(f)
        status_tuple = result.get("stream")
        if status_tuple and status_tuple[0] == "FOUND":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File rejected by security scan.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("ClamAV scan error: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Security scanner unavailable. Please try again later.",
        )
