import logging
import uuid
from pathlib import Path
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded

from app.config import settings
from app.db import (
    fetch_expired_records,
    get_file_for_owner,
    get_job_internal,
    init_db,
    insert_file,
    update_job,
)
from app.ephemeral_secrets import pop_ephemeral_secret
from app.sse import is_job_cancelled, publish_job_event
from app.workers.celery_app import celery_app
from app.workers.engines.annotate import add_page_numbers, add_watermark, apply_edit_annotations
from app.workers.engines.compress import compress_image, compress_pdf
from app.workers.engines.convert import images_to_pdf, pdf_to_jpg
from app.workers.engines.doc_extract import pdf_to_excel, pdf_to_word
from app.workers.engines.edit_text import apply_pdf_text_edits
from app.workers.engines.nexua_convert import run_nexua_conversion
from app.workers.engines.ocr import ocr_pdf
from app.workers.engines.office import convert_office_to_pdf
from app.workers.engines.pdf_core import (
    DocumentProcessingError,
    crop_pdf,
    extract_pages,
    merge_pdfs,
    organize_pdf,
    remove_pages,
    rotate_pdf,
    split_pdf,
)
from app.workers.engines.pdf_security import protect_pdf
from app.workers.engines.redact import redact_pdf
from app.workers.engines.upscale import upscale_images

logger = logging.getLogger("cubelovepdf.worker")


def _progress(job_id: str, pct: int, message: str) -> None:
    update_job(job_id, status="processing", progress=pct, message=message)
    publish_job_event(job_id, {"id": job_id, "status": "processing", "progress": pct, "message": message})


def _determine_output_spec(tool: str, input_records: list[dict[str, Any]]) -> tuple[str, str, str]:
    if tool == "split":
        return ".zip", "application/zip", "split-pages.zip"
    if tool == "compress":
        first_mime = input_records[0]["mime_type"]
        ext_map = {
            "application/pdf": (".pdf", "application/pdf", "compressed.pdf"),
            "image/jpeg": (".jpg", "image/jpeg", "compressed.jpg"),
            "image/png": (".png", "image/png", "compressed.png"),
            "image/webp": (".webp", "image/webp", "compressed.webp"),
        }
        return ext_map.get(first_mime, (".pdf", "application/pdf", "compressed.pdf"))
    if tool == "pdf_to_jpg":
        return ".bin", "application/octet-stream", "pages"
    if tool == "pdf_to_word":
        return (
            ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "converted.docx",
        )
    if tool == "pdf_to_excel":
        return (
            ".xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "extracted-tables.xlsx",
        )
    return ".pdf", "application/pdf", f"{tool}-result.pdf"


@celery_app.task(name="app.workers.tasks.cleanup_expired_files")
def cleanup_expired_files() -> dict[str, int]:
    init_db()
    expired_files, expired_jobs = fetch_expired_records()
    deleted_disk = 0
    for f in expired_files:
        folder = settings.uploads_dir if f["storage_kind"] == "upload" else settings.results_dir
        target = folder / f["stored_name"]
        try:
            if target.exists():
                target.unlink()
                deleted_disk += 1
        except OSError as exc:
            logger.error("Failed to remove expired file: %s", type(exc).__name__)
    return {"expired_files": len(expired_files), "expired_jobs": len(expired_jobs), "deleted_disk": deleted_disk}


@celery_app.task(name="app.workers.tasks.process_job", bind=True)
def process_job(self, job_id: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
    init_db()
    options = options or {}
    job = get_job_internal(job_id)
    if not job:
        return {"status": "missing"}
    if is_job_cancelled(job_id):
        update_job(job_id, status="cancelled", message="Cancelled")
        return {"status": "cancelled"}

    owner_hash = job["owner_token_hash"]
    tool = job["tool"]
    input_ids: list[str] = job["input_file_ids"]

    input_records: list[dict[str, Any]] = []
    input_paths: list[Path] = []
    for fid in input_ids:
        rec = get_file_for_owner(fid, owner_hash)
        if not rec:
            update_job(job_id, status="failed", progress=100, message="Input file not found or expired.")
            return {"status": "failed"}
        p = settings.uploads_dir / rec["stored_name"]
        if not p.exists():
            update_job(job_id, status="failed", progress=100, message="Input file missing on server.")
            return {"status": "failed"}
        input_records.append(rec)
        input_paths.append(p)

    _progress(job_id, 5, "Starting job")

    def progress_cb(pct: int, msg: str) -> None:
        _progress(job_id, pct, msg)

    def cancel_cb() -> bool:
        return is_job_cancelled(job_id)

    result_id = uuid.uuid4().hex
    out_ext, out_mime, out_display = _determine_output_spec(tool, input_records)
    out_stored = f"{result_id}{out_ext}"
    out_path = settings.results_dir / out_stored

    try:
        if tool == "merge":
            meta = merge_pdfs(input_paths, out_path, progress_cb=progress_cb, cancel_cb=cancel_cb)
        elif tool == "split":
            meta = split_pdf(
                input_paths[0],
                out_path,
                mode=str(options.get("mode", "each")),
                ranges=str(options.get("ranges", "")),
                every_n=int(options.get("every_n", 1)),
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
        elif tool == "remove_pages":
            meta = remove_pages(
                input_paths[0],
                out_path,
                pages_to_remove=[int(p) for p in options.get("pages", [])],
                progress_cb=progress_cb,
            )
        elif tool == "extract_pages":
            meta = extract_pages(
                input_paths[0],
                out_path,
                pages_to_extract=[int(p) for p in options.get("pages", [])],
                progress_cb=progress_cb,
            )
        elif tool == "organize":
            meta = organize_pdf(
                input_paths,
                out_path,
                page_order=list(options.get("page_order", [])),
                progress_cb=progress_cb,
            )
        elif tool == "rotate":
            pages_opt = options.get("pages")
            meta = rotate_pdf(
                input_paths[0],
                out_path,
                angle=int(options.get("angle", 90)),
                pages=[int(p) for p in pages_opt] if pages_opt else None,
                progress_cb=progress_cb,
            )
        elif tool == "crop":
            pages_opt = options.get("pages")
            meta = crop_pdf(
                input_paths[0],
                out_path,
                box_norm=dict(options.get("box", {})),
                pages=[int(p) for p in pages_opt] if pages_opt else None,
                progress_cb=progress_cb,
            )
        elif tool == "compress":
            level = str(options.get("level", "medium"))
            raw_q = options.get("quality")
            quality = int(raw_q) if raw_q is not None and str(raw_q).strip() != "" else None
            raw_tkb = options.get("target_kb")
            target_kb = int(raw_tkb) if raw_tkb is not None and str(raw_tkb).strip() != "" else None
            first_mime = input_records[0]["mime_type"]
            if first_mime == "application/pdf":
                meta = compress_pdf(
                    input_paths[0],
                    out_path,
                    level=level,
                    quality=quality,
                    target_kb=target_kb,
                    progress_cb=progress_cb,
                    cancel_cb=cancel_cb,
                )
            else:
                meta = compress_image(
                    input_paths[0],
                    out_path,
                    mime_type=first_mime,
                    level=level,
                    quality=quality,
                    target_kb=target_kb,
                    progress_cb=progress_cb,
                )
        elif tool == "word_to_pdf":
            meta = convert_office_to_pdf(input_paths[0], out_path, kind="word", progress_cb=progress_cb, cancel_cb=cancel_cb)
        elif tool == "excel_to_pdf":
            meta = convert_office_to_pdf(
                input_paths[0],
                out_path,
                kind="excel",
                fit_to_width=bool(options.get("fit_to_width", True)),
                orientation=str(options.get("orientation", "portrait")),
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
        elif tool == "ppt_to_pdf":
            meta = convert_office_to_pdf(input_paths[0], out_path, kind="powerpoint", progress_cb=progress_cb, cancel_cb=cancel_cb)
        elif tool == "jpg_to_pdf":
            meta = images_to_pdf(
                input_paths,
                out_path,
                orientation=str(options.get("orientation", "portrait")),
                margin_pt=int(options.get("margin_pt", 24)),
                progress_cb=progress_cb,
            )
        elif tool == "pdf_to_jpg":
            meta = pdf_to_jpg(
                input_paths[0],
                out_path,
                quality=int(options.get("quality", 85)),
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
            if meta.get("is_zip"):
                final_ext, out_mime, out_display = ".zip", "application/zip", "pages.zip"
            else:
                final_ext, out_mime, out_display = ".jpg", "image/jpeg", "page_1.jpg"
            final_stored = f"{result_id}{final_ext}"
            final_path = settings.results_dir / final_stored
            out_path.replace(final_path)
            out_path = final_path
            out_stored = final_stored
        elif tool == "protect":
            pw = pop_ephemeral_secret(job_id)
            meta = protect_pdf(input_paths[0], out_path, password=pw, progress_cb=progress_cb)
        elif tool == "page_numbers":
            meta = add_page_numbers(
                input_paths[0],
                out_path,
                position=str(options.get("position", "bottom-center")),
                fmt=str(options.get("format", "1")),
                start_number=int(options.get("start_number", 1)),
                progress_cb=progress_cb,
            )
        elif tool == "watermark":
            img_path = input_paths[1] if len(input_paths) > 1 else None
            meta = add_watermark(
                input_paths[0],
                out_path,
                text=str(options.get("text", "CONFIDENTIAL")),
                image_path=img_path,
                opacity=float(options.get("opacity", 0.25)),
                angle=float(options.get("angle", 45)),
                position=str(options.get("position", "center")),
                progress_cb=progress_cb,
            )
        elif tool == "ocr":
            meta = ocr_pdf(
                input_paths[0],
                out_path,
                language=str(options.get("language", "eng+tam")),
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
        elif tool == "pdf_to_word":
            meta = pdf_to_word(input_paths[0], out_path, progress_cb=progress_cb, cancel_cb=cancel_cb)
        elif tool == "pdf_to_excel":
            meta = pdf_to_excel(input_paths[0], out_path, progress_cb=progress_cb)
        elif tool == "edit":
            edits_list = list(options.get("edits", []))
            items_list = list(options.get("items", []))
            if not edits_list and not items_list:
                raise DocumentProcessingError("Add at least one text edit, patch, or annotation first.")
            if edits_list and items_list:
                # Patches go under the new text (as in the editor), other annotations on top of it.
                # Items up to the last patch stay together so a patch still covers what was drawn before it.
                split = max((i + 1 for i, it in enumerate(items_list) if it.get("type") == "erase"), default=0)
                tmp_patched = out_path.with_suffix(".patched.pdf")
                tmp_edited = out_path.with_suffix(".text_edited.pdf")
                try:
                    if split:
                        apply_edit_annotations(input_paths[0], tmp_patched, items=items_list[:split], progress_cb=progress_cb)
                    meta = apply_pdf_text_edits(
                        tmp_patched if split else input_paths[0],
                        tmp_edited,
                        edits=edits_list,
                        confirm_break_signature=bool(options.get("confirm_break_signature", False)),
                        progress_cb=progress_cb,
                    )
                    if items_list[split:]:
                        apply_edit_annotations(tmp_edited, out_path, items=items_list[split:], progress_cb=progress_cb)
                    else:
                        tmp_edited.replace(out_path)
                finally:
                    tmp_patched.unlink(missing_ok=True)
                    tmp_edited.unlink(missing_ok=True)
                meta["items_applied"] = len(items_list)
            elif edits_list:
                meta = apply_pdf_text_edits(
                    input_paths[0],
                    out_path,
                    edits=edits_list,
                    confirm_break_signature=bool(options.get("confirm_break_signature", False)),
                    progress_cb=progress_cb,
                )
            else:
                meta = apply_edit_annotations(
                    input_paths[0],
                    out_path,
                    items=items_list,
                    progress_cb=progress_cb,
                )
        elif tool == "edit_text":
            meta = apply_pdf_text_edits(
                input_paths[0],
                out_path,
                edits=list(options.get("edits", [])),
                confirm_break_signature=bool(options.get("confirm_break_signature", False)),
                progress_cb=progress_cb,
            )
        elif tool == "redact":
            meta = redact_pdf(
                input_paths[0],
                out_path,
                boxes=list(options.get("boxes", [])),
                progress_cb=progress_cb,
            )
        elif tool == "upscale":
            final_path, out_ext, out_mime, out_display, meta, prev_before, prev_after = upscale_images(
                input_paths=input_paths,
                input_mimes=[r["mime_type"] for r in input_records],
                output_base_path=settings.results_dir / result_id,
                scale=float(options.get("scale", 2)),
                mode=str(options.get("mode", "ai")),
                output_format=str(options.get("output_format", "same")),
                quality=int(options.get("quality", 90)),
                progress_cb=progress_cb,
                cancel_cb=cancel_cb,
            )
            out_path = final_path
            out_stored = final_path.name
            if prev_before is not None:
                pb_id = uuid.uuid4().hex
                pb_name = f"{pb_id}.png"
                (settings.results_dir / pb_name).write_bytes(prev_before)
                insert_file(
                    file_id=pb_id,
                    owner_token_hash=owner_hash,
                    stored_name=pb_name,
                    display_name="preview_before.png",
                    mime_type="image/png",
                    size_bytes=len(prev_before),
                    storage_kind="result",
                    expires_at=job["expires_at"],
                )
                meta["preview_before_id"] = pb_id
            if prev_after is not None:
                pa_id = uuid.uuid4().hex
                pa_name = f"{pa_id}.png"
                (settings.results_dir / pa_name).write_bytes(prev_after)
                insert_file(
                    file_id=pa_id,
                    owner_token_hash=owner_hash,
                    stored_name=pa_name,
                    display_name="preview_after.png",
                    mime_type="image/png",
                    size_bytes=len(prev_after),
                    storage_kind="result",
                    expires_at=job["expires_at"],
                )
                meta["preview_after_id"] = pa_id
        else:
            final_path, out_ext, out_mime, out_display, meta = run_nexua_conversion(
                tool=tool,
                input_path=input_paths[0],
                output_path=settings.results_dir / result_id,
                options=options,
                cancel_cb=cancel_cb,
            )
            out_path = final_path
            out_stored = final_path.name

        if cancel_cb():
            if out_path.exists():
                out_path.unlink(missing_ok=True)
            update_job(job_id, status="cancelled", message="Cancelled")
            return {"status": "cancelled"}

        out_size = out_path.stat().st_size
        insert_file(
            file_id=result_id,
            owner_token_hash=owner_hash,
            stored_name=out_stored,
            display_name=out_display,
            mime_type=out_mime,
            size_bytes=out_size,
            storage_kind="result",
            expires_at=job["expires_at"],
        )
        update_job(
            job_id,
            status="done",
            progress=100,
            message="Done",
            result_file_id=result_id,
            result_meta=meta,
        )
        publish_job_event(
            job_id,
            {
                "id": job_id,
                "status": "done",
                "progress": 100,
                "message": "Done",
                "result_file_id": result_id,
                "result_meta": meta,
            },
        )
        return {"status": "done", "result_file_id": result_id}

    except DocumentProcessingError as exc:
        if out_path.exists():
            out_path.unlink(missing_ok=True)
        if cancel_cb():
            # The user pressed Cancel: keep the job "cancelled" instead of reporting a failure
            update_job(job_id, status="cancelled", message="Cancelled")
            return {"status": "cancelled"}
        update_job(job_id, status="failed", progress=100, message=str(exc))
        publish_job_event(job_id, {"id": job_id, "status": "failed", "progress": 100, "message": str(exc)})
        return {"status": "failed", "message": str(exc)}
    except SoftTimeLimitExceeded:
        if out_path.exists():
            out_path.unlink(missing_ok=True)
        msg = "This file took too long to process. Try a smaller file, or ask the admin to raise JOB_TIME_LIMIT_SECONDS."
        update_job(job_id, status="failed", progress=100, message=msg)
        publish_job_event(job_id, {"id": job_id, "status": "failed", "progress": 100, "message": msg})
        return {"status": "failed", "message": msg}
    except Exception as exc:
        if out_path.exists():
            out_path.unlink(missing_ok=True)
        logger.error("Job %s failed unexpectedly: %s", job_id, type(exc).__name__)
        msg = "Processing failed due to an unexpected document error."
        update_job(job_id, status="failed", progress=100, message=msg)
        publish_job_event(job_id, {"id": job_id, "status": "failed", "progress": 100, "message": msg})
        return {"status": "failed", "message": msg}
    finally:
        pop_ephemeral_secret(job_id)
