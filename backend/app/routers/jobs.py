import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.db import (
    delete_job_for_owner,
    get_file_for_owner,
    get_job_for_owner,
    insert_job,
    list_recent_jobs,
    update_job,
)
from app.ephemeral_secrets import store_ephemeral_secret
from app.rate_limit import limiter
from app.security import require_session_token_hash, verify_csrf
from app.sse import job_event_stream, mark_job_cancelled
from app.workers.tasks import process_job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

SUPPORTED_TOOLS = {
    "merge",
    "split",
    "remove_pages",
    "extract_pages",
    "organize",
    "rotate",
    "compress",
    "word_to_pdf",
    "excel_to_pdf",
    "jpg_to_pdf",
    "pdf_to_jpg",
    "protect",
    "edit",
    "edit_text",
    "page_numbers",
    "watermark",
    "crop",
    "ocr",
    "pdf_to_word",
    "pdf_to_excel",
    "ppt_to_pdf",
    "redact",
    "upscale",
    # Merged from CubeNexua (AGPL-free)
    "jpg_to_png",
    "png_to_jpg",
    "jpg_to_webp",
    "png_to_webp",
    "webp_to_jpg",
    "webp_to_png",
    "png_to_ico",
    "tiff_to_jpg",
    "avif_to_jpg",
    "resize_image",
    "pdf_to_png",
    "pdf_to_txt",
    "pdf_to_markdown",
    "pdf_to_html",
    "pdf_to_pptx",
    "docx_to_txt",
    "docx_to_html",
    "txt_to_pdf",
    "txt_to_docx",
    "markdown_to_docx",
    "html_to_docx",
    "html_to_pdf",
    "rtf_to_pdf",
    "xlsx_to_csv",
    "csv_to_xlsx",
    "xls_to_xlsx",
    "csv_to_pdf",
    "xlsx_to_html",
    "xlsx_to_json",
    "json_to_xlsx",
    "json_to_csv",
    "csv_to_json",
    "xml_to_json",
    "json_to_xml",
    "md_to_html",
    "html_to_md",
    "heic_to_jpg",
    "heic_to_png",
    "svg_to_png",
    "png_to_svg",
    "odt_to_docx",
    "doc_to_docx",
    "docx_to_odt",
    "docx_to_rtf",
    "xlsx_to_ods",
    "ods_to_xlsx",
    "ppt_to_pptx",
    "pptx_to_odp",
    "odp_to_pptx",
    "pptx_to_jpg",
    "pptx_to_png",
    "epub_to_pdf",
    "pdf_to_epub",
    "rar_to_zip",
    "mp4_to_mov",
    "mov_to_mp4",
    "mp4_to_gif",
    "gif_to_mp4",
    "mp4_to_webm",
    "compress_video",
    "video_to_mp3",
    "mp3_to_wav",
    "wav_to_mp3",
    "mp3_to_flac",
    "flac_to_mp3",
    "m4a_to_mp3",
    "audio_to_text",
}


class CreateJobRequest(BaseModel):
    tool: str
    input_file_ids: list[str] = Field(min_length=1, max_length=100)
    options: dict[str, Any] = Field(default_factory=dict)


@router.post("", dependencies=[Depends(verify_csrf)])
@limiter.limit(settings.RATE_LIMIT_JOBS)
def create_job(
    payload: CreateJobRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    if payload.tool not in SUPPORTED_TOOLS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported tool.")
    if payload.tool == "upscale" and len(payload.input_file_ids) > settings.UPSCALE_MAX_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Upscale Image supports at most {settings.UPSCALE_MAX_FILES} files per job.",
        )

    owner_hash = require_session_token_hash(request, response)
    for fid in payload.input_file_ids:
        if not get_file_for_owner(fid, owner_hash):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Input file not found.")

    job_id = uuid.uuid4().hex
    password = payload.options.get("password")
    if isinstance(password, str) and password:
        store_ephemeral_secret(job_id, password)
    clean_options = {k: v for k, v in payload.options.items() if k != "password"}
    job = insert_job(job_id=job_id, owner_token_hash=owner_hash, tool=payload.tool, input_file_ids=payload.input_file_ids)
    process_job.delay(job_id, clean_options)
    return job


@router.get("/recent")
def recent_jobs(request: Request, response: Response) -> list[dict[str, Any]]:
    owner_hash = require_session_token_hash(request, response)
    return list_recent_jobs(owner_hash)


@router.get("/{job_id}")
def get_job(job_id: str, request: Request, response: Response) -> dict[str, Any]:
    owner_hash = require_session_token_hash(request, response)
    job = get_job_for_owner(job_id, owner_hash)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return job


@router.get("/{job_id}/events")
async def job_events(job_id: str, request: Request, response: Response) -> StreamingResponse:
    owner_hash = require_session_token_hash(request, response)
    job = get_job_for_owner(job_id, owner_hash)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return StreamingResponse(
        job_event_stream(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{job_id}/cancel", dependencies=[Depends(verify_csrf)])
def cancel_job(job_id: str, request: Request, response: Response) -> dict[str, str]:
    owner_hash = require_session_token_hash(request, response)
    job = get_job_for_owner(job_id, owner_hash)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job["status"] in {"queued", "processing"}:
        mark_job_cancelled(job_id)
        update_job(job_id, status="cancelled", message="Cancelled by user")
    return {"status": "cancelled"}


@router.delete("/{job_id}", dependencies=[Depends(verify_csrf)])
def delete_job(job_id: str, request: Request, response: Response) -> dict[str, str]:
    owner_hash = require_session_token_hash(request, response)
    job = get_job_for_owner(job_id, owner_hash)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    deleted_files = delete_job_for_owner(job_id, owner_hash)
    for f in deleted_files:
        folder = settings.uploads_dir if f["storage_kind"] == "upload" else settings.results_dir
        (folder / f["stored_name"]).unlink(missing_ok=True)
    return {"status": "deleted"}
