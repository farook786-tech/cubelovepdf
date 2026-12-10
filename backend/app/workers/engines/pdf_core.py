import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable
import zipfile

import pikepdf

from app.config import settings


class DocumentProcessingError(Exception):
    """User-facing processing error without leaking sensitive paths or filenames."""


def run_program(
    cmd: list[str],
    cancel_cb: Callable[[], bool] | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run an external program (LibreOffice, ffmpeg, ...); kill it when the job is cancelled or out of time."""
    # Stop before Celery's soft limit (JOB_TIME_LIMIT_SECONDS - 15) so the user gets a clear message
    deadline = time.monotonic() + max(5, settings.JOB_TIME_LIMIT_SECONDS - 20)
    proc = subprocess.Popen(
        cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )
    while True:
        try:
            out, err = proc.communicate(timeout=0.5)
            return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            cancelled = bool(cancel_cb and cancel_cb())
            if cancelled or time.monotonic() > deadline:
                # LibreOffice starts child processes, so stop the whole group
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                if cancelled:
                    raise DocumentProcessingError("Job was cancelled.")
                raise DocumentProcessingError(
                    "This file took too long to process. Try a smaller file, or ask the admin to raise JOB_TIME_LIMIT_SECONDS."
                )


def open_pdf_safe(path: Path, password: str | None = None) -> pikepdf.Pdf:
    try:
        if password is not None:
            return pikepdf.open(path, password=password)
        return pikepdf.open(path)
    except pikepdf.PasswordError:
        raise DocumentProcessingError("PDF is password-protected or the supplied password is incorrect.")
    except pikepdf.PdfError:
        raise DocumentProcessingError("The PDF file appears to be damaged or invalid.")


def parse_page_ranges(spec: str, total_pages: int) -> list[list[int]]:
    """Parse specs like '1-3, 5, 7-9' into 0-based page index groups."""
    groups: list[list[int]] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            pieces = part.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError:
                raise DocumentProcessingError(f"Invalid page range: {part}")
            if start < 1 or end > total_pages or start > end:
                raise DocumentProcessingError(f"Page range out of bounds (1-{total_pages}): {part}")
            groups.append(list(range(start - 1, end)))
        else:
            try:
                page = int(part)
            except ValueError:
                raise DocumentProcessingError(f"Invalid page number: {part}")
            if page < 1 or page > total_pages:
                raise DocumentProcessingError(f"Page number out of bounds (1-{total_pages}): {part}")
            groups.append([page - 1])
    if not groups:
        raise DocumentProcessingError("Please specify at least one valid page or range.")
    return groups


def merge_pdfs(
    input_paths: list[Path],
    output_path: Path,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    if len(input_paths) < 2:
        raise DocumentProcessingError("Please upload at least 2 PDF files to merge.")

    merged = pikepdf.Pdf.new()
    total = len(input_paths)
    total_pages = 0
    try:
        for idx, path in enumerate(input_paths):
            if cancel_cb and cancel_cb():
                raise DocumentProcessingError("Job was cancelled.")
            with open_pdf_safe(path) as src:
                merged.pages.extend(src.pages)
                total_pages += len(src.pages)
            if progress_cb:
                progress_cb(10 + int(((idx + 1) / total) * 75), f"Merged file {idx + 1} of {total}")

        if progress_cb:
            progress_cb(90, "Writing merged PDF")
        merged.save(output_path)
    finally:
        merged.close()

    return {"pages": total_pages, "files_merged": total}


def split_pdf(
    input_path: Path,
    output_zip_path: Path,
    mode: str = "each",
    ranges: str = "",
    every_n: int = 1,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    with open_pdf_safe(input_path) as src:
        total = len(src.pages)
        if total == 0:
            raise DocumentProcessingError("PDF has no pages.")

        if mode == "each":
            groups = [[i] for i in range(total)]
        elif mode == "every_n":
            n = max(1, int(every_n))
            groups = [list(range(i, min(i + n, total))) for i in range(0, total, n)]
        elif mode == "range":
            groups = parse_page_ranges(ranges, total)
        else:
            raise DocumentProcessingError("Unsupported split mode.")

        tmp_dir = output_zip_path.parent / f"split_{output_zip_path.stem}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        created_parts: list[Path] = []
        try:
            with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for idx, page_indices in enumerate(groups):
                    if cancel_cb and cancel_cb():
                        raise DocumentProcessingError("Job was cancelled.")
                    part_pdf = pikepdf.Pdf.new()
                    try:
                        for pi in page_indices:
                            part_pdf.pages.append(src.pages[pi])
                        part_path = tmp_dir / f"part_{idx + 1}.pdf"
                        part_pdf.save(part_path)
                        created_parts.append(part_path)
                        zf.write(part_path, arcname=f"part_{idx + 1}.pdf")
                    finally:
                        part_pdf.close()
                    if progress_cb:
                        progress_cb(10 + int(((idx + 1) / len(groups)) * 85), f"Split part {idx + 1} of {len(groups)}")
        finally:
            for p in created_parts:
                p.unlink(missing_ok=True)
            tmp_dir.rmdir()

    return {"parts": len(groups), "total_pages": total}


def remove_pages(
    input_path: Path,
    output_path: Path,
    pages_to_remove: list[int],
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    remove_set = set(pages_to_remove)
    with open_pdf_safe(input_path) as src:
        total = len(src.pages)
        keep_indices = [i for i in range(total) if (i + 1) not in remove_set]
        if not keep_indices:
            raise DocumentProcessingError("Cannot remove all pages from a PDF.")
        out = pikepdf.Pdf.new()
        try:
            for i in keep_indices:
                out.pages.append(src.pages[i])
            if progress_cb:
                progress_cb(85, "Saving PDF")
            out.save(output_path)
        finally:
            out.close()
    return {"remaining_pages": len(keep_indices), "removed": total - len(keep_indices)}


def extract_pages(
    input_path: Path,
    output_path: Path,
    pages_to_extract: list[int],
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    if not pages_to_extract:
        raise DocumentProcessingError("Select at least one page to extract.")
    with open_pdf_safe(input_path) as src:
        total = len(src.pages)
        out = pikepdf.Pdf.new()
        try:
            for p in pages_to_extract:
                if p < 1 or p > total:
                    raise DocumentProcessingError(f"Page {p} is out of range (1-{total}).")
                out.pages.append(src.pages[p - 1])
            if progress_cb:
                progress_cb(85, "Saving extracted PDF")
            out.save(output_path)
        finally:
            out.close()
    return {"extracted_pages": len(pages_to_extract)}


def organize_pdf(
    input_paths: list[Path],
    output_path: Path,
    page_order: list[dict],
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    """page_order: list of {'file_index': int, 'page': int (1-based)}."""
    if not page_order:
        raise DocumentProcessingError("No pages specified in organized order.")
    opened = [open_pdf_safe(p) for p in input_paths]
    out = pikepdf.Pdf.new()
    try:
        for idx, item in enumerate(page_order):
            f_idx = int(item.get("file_index", 0))
            p_num = int(item.get("page", 1))
            if f_idx < 0 or f_idx >= len(opened):
                raise DocumentProcessingError("Invalid source file index.")
            src = opened[f_idx]
            if p_num < 1 or p_num > len(src.pages):
                raise DocumentProcessingError(f"Page {p_num} out of range.")
            out.pages.append(src.pages[p_num - 1])
            if progress_cb and idx % 5 == 0:
                progress_cb(15 + int(((idx + 1) / len(page_order)) * 75), "Organizing pages")
        out.save(output_path)
    finally:
        out.close()
        for src in opened:
            src.close()
    return {"pages": len(page_order)}


def rotate_pdf(
    input_path: Path,
    output_path: Path,
    angle: int = 90,
    pages: list[int] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    if angle not in {90, 180, 270, -90}:
        raise DocumentProcessingError("Rotation angle must be 90, 180, or 270 degrees.")
    with open_pdf_safe(input_path) as pdf:
        target_set = set(pages) if pages else set(range(1, len(pdf.pages) + 1))
        for idx, page in enumerate(pdf.pages):
            if (idx + 1) in target_set:
                page.rotate(angle, relative=True)
        if progress_cb:
            progress_cb(85, "Saving rotated PDF")
        pdf.save(output_path)
    return {"rotated_pages": len(target_set), "angle": angle}


def crop_pdf(
    input_path: Path,
    output_path: Path,
    box_norm: dict,
    pages: list[int] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    """Crop pages using normalized coordinates (0..1 from top-left: x, y, width, height)."""
    x = float(box_norm.get("x", 0.0))
    y = float(box_norm.get("y", 0.0))
    w = float(box_norm.get("width", 1.0))
    h = float(box_norm.get("height", 1.0))
    if w <= 0.02 or h <= 0.02 or x < 0 or y < 0 or x + w > 1.01 or y + h > 1.01:
        raise DocumentProcessingError("Invalid crop box dimensions.")

    with open_pdf_safe(input_path) as pdf:
        target_set = set(pages) if pages else set(range(1, len(pdf.pages) + 1))
        for idx, page in enumerate(pdf.pages):
            if (idx + 1) in target_set:
                mb = [float(v) for v in page.MediaBox]
                pw = mb[2] - mb[0]
                ph = mb[3] - mb[1]
                llx = mb[0] + x * pw
                urx = mb[0] + (x + w) * pw
                ury = mb[3] - y * ph
                lly = mb[3] - (y + h) * ph
                page.CropBox = pikepdf.Array([llx, lly, urx, ury])
                page.MediaBox = pikepdf.Array([llx, lly, urx, ury])
        if progress_cb:
            progress_cb(85, "Saving cropped PDF")
        pdf.save(output_path)
    return {"cropped_pages": len(target_set)}
