import io
import shutil
from pathlib import Path
from typing import Callable

import pikepdf
from PIL import Image

from app.workers.engines.pdf_core import DocumentProcessingError, open_pdf_safe

LEVEL_CONFIG = {
    "low": {"jpg_quality": 85, "max_dim": 2400, "webp_quality": 85},
    "medium": {"jpg_quality": 65, "max_dim": 1600, "webp_quality": 65},
    "high": {"jpg_quality": 45, "max_dim": 1100, "webp_quality": 45},
}


def _resolve_compress_cfg(level: str, quality: int | None) -> dict:
    cfg = dict(LEVEL_CONFIG.get(level, LEVEL_CONFIG["medium"]))
    if quality is not None:
        q = max(10, min(95, int(quality)))
        cfg["jpg_quality"] = q
        cfg["webp_quality"] = q
        cfg["max_dim"] = int(900 + (q / 95.0) * 1800)
        cfg["custom_quality"] = q
    return cfg


def _encode_image_bytes(work: Image.Image, mime_type: str, q: int, colors: int | None = None) -> bytes:
    buf = io.BytesIO()
    if mime_type == "image/jpeg":
        img_out = work if work.mode in ("RGB", "L") else work.convert("RGB")
        img_out.save(buf, format="JPEG", quality=q, optimize=True)
    elif mime_type == "image/png":
        img_out = work
        if colors is not None:
            img_out = work.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors)
        img_out.save(buf, format="PNG", optimize=True, compress_level=9)
    elif mime_type == "image/webp":
        work.save(buf, format="WEBP", quality=q, method=6)
    else:
        raise DocumentProcessingError("Unsupported image format for compression.")
    return buf.getvalue()


def _compress_image_to_target(work: Image.Image, mime_type: str, target_bytes: int) -> bytes:
    """Iteratively tune quality/palette and dimensions to fit <= target_bytes as closely as possible."""
    best_under: bytes | None = None
    smallest_overall: bytes | None = None

    for scale in (1.0, 0.85, 0.7, 0.55, 0.4, 0.25):
        candidate_img = work.copy()
        if scale < 1.0:
            nw = max(32, int(work.width * scale))
            nh = max(32, int(work.height * scale))
            candidate_img = candidate_img.resize((nw, nh), Image.Resampling.LANCZOS)

        if mime_type == "image/png":
            for cols in (None, 256, 128, 64, 32, 16):
                data = _encode_image_bytes(candidate_img, mime_type, 90, colors=cols)
                if smallest_overall is None or len(data) < len(smallest_overall):
                    smallest_overall = data
                if len(data) <= target_bytes:
                    if best_under is None or len(data) > len(best_under):
                        best_under = data
                    break
            if best_under is not None:
                return best_under
        else:
            lo, hi = 10, 95
            local_best: bytes | None = None
            while lo <= hi:
                mid = (lo + hi) // 2
                data = _encode_image_bytes(candidate_img, mime_type, mid)
                if smallest_overall is None or len(data) < len(smallest_overall):
                    smallest_overall = data
                if len(data) <= target_bytes:
                    local_best = data
                    lo = mid + 1
                else:
                    hi = mid - 1
            if local_best is not None:
                return local_best

    return best_under or smallest_overall or b""


def compress_image(
    input_path: Path,
    output_path: Path,
    mime_type: str,
    level: str = "medium",
    quality: int | None = None,
    target_kb: int | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    cfg = _resolve_compress_cfg(level, quality)
    before_bytes = input_path.stat().st_size
    target_bytes = max(2048, int(target_kb) * 1024) if target_kb is not None and int(target_kb) > 0 else None

    try:
        with Image.open(input_path) as img:
            if progress_cb:
                progress_cb(30, "Optimizing image")
            work = img.copy()
            if target_bytes is not None:
                compressed_bytes = _compress_image_to_target(work, mime_type, target_bytes)
            else:
                if max(work.size) > cfg["max_dim"]:
                    work.thumbnail((cfg["max_dim"], cfg["max_dim"]), Image.Resampling.LANCZOS)

                if mime_type == "image/png":
                    cols = None
                    if "custom_quality" in cfg:
                        if cfg["custom_quality"] < 80:
                            cols = max(32, min(256, int(cfg["custom_quality"] * 3.2)))
                    elif level in ("medium", "high"):
                        cols = 256 if level == "medium" else 128
                    compressed_bytes = _encode_image_bytes(work, mime_type, 90, colors=cols)
                else:
                    q = cfg["webp_quality"] if mime_type == "image/webp" else cfg["jpg_quality"]
                    compressed_bytes = _encode_image_bytes(work, mime_type, q)
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("Could not read image file; it may be damaged.")

    if len(compressed_bytes) < before_bytes:
        output_path.write_bytes(compressed_bytes)
        after_bytes = len(compressed_bytes)
        already_optimal = False
    else:
        shutil.copyfile(input_path, output_path)
        after_bytes = before_bytes
        already_optimal = True

    if progress_cb:
        progress_cb(95, "Finalizing")

    meta = {
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "already_optimal": already_optimal,
    }
    if target_bytes is not None:
        meta["target_kb"] = int(target_kb)
        meta["target_met"] = after_bytes <= target_bytes
    return meta


def _compress_pdf_pass(
    input_path: Path,
    tmp_path: Path,
    jpg_quality: int,
    max_dim: int,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> int:
    with open_pdf_safe(input_path) as pdf:
        total_pages = len(pdf.pages)
        for p_idx, page in enumerate(pdf.pages):
            if cancel_cb and cancel_cb():
                raise DocumentProcessingError("Job was cancelled.")
            resources = page.get("/Resources")
            if resources and "/XObject" in resources:
                xobjs = resources["/XObject"]
                for name in list(xobjs.keys()):
                    obj = xobjs[name]
                    if obj.get("/Subtype") == "/Image":
                        try:
                            pdf_img = pikepdf.PdfImage(obj)
                            pil_img = pdf_img.as_pil_image()
                            if max(pil_img.size) > max_dim:
                                pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                            if pil_img.mode not in ("RGB", "L"):
                                pil_img = pil_img.convert("RGB")
                            jbuf = io.BytesIO()
                            pil_img.save(jbuf, format="JPEG", quality=jpg_quality, optimize=True)
                            raw_jpeg = jbuf.getvalue()
                            if len(raw_jpeg) < len(bytes(obj.read_raw_bytes())):
                                obj.write(raw_jpeg, filter=pikepdf.Name("/DCTDecode"))
                                obj["/ColorSpace"] = pikepdf.Name("/DeviceRGB") if pil_img.mode == "RGB" else pikepdf.Name("/DeviceGray")
                                obj["/BitsPerComponent"] = 8
                                obj["/Width"] = pil_img.width
                                obj["/Height"] = pil_img.height
                        except Exception:
                            continue
            if progress_cb and total_pages > 0:
                progress_cb(10 + int(((p_idx + 1) / total_pages) * 75), f"Compressing page {p_idx + 1} of {total_pages}")

        pdf.remove_unreferenced_resources()
        pdf.save(
            tmp_path,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            recompress_flate=True,
        )
    return tmp_path.stat().st_size


def compress_pdf(
    input_path: Path,
    output_path: Path,
    level: str = "medium",
    quality: int | None = None,
    target_kb: int | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    cfg = _resolve_compress_cfg(level, quality)
    before_bytes = input_path.stat().st_size
    target_bytes = max(2048, int(target_kb) * 1024) if target_kb is not None and int(target_kb) > 0 else None
    tmp_path = output_path.with_suffix(".tmp.pdf")

    if target_bytes is not None:
        best_tmp = output_path.with_suffix(".best.pdf")
        best_size: int | None = None
        for q_try, dim_try in ((80, 2200), (65, 1600), (45, 1200), (30, 900), (18, 700)):
            sz = _compress_pdf_pass(input_path, tmp_path, q_try, dim_try, progress_cb=progress_cb, cancel_cb=cancel_cb)
            if sz <= target_bytes:
                if best_size is None or sz > best_size:
                    tmp_path.replace(best_tmp)
                    best_size = sz
                break
            if best_size is None or sz < best_size:
                tmp_path.replace(best_tmp)
                best_size = sz
        if best_tmp.exists():
            best_tmp.replace(tmp_path)
        tmp_size = tmp_path.stat().st_size
    else:
        tmp_size = _compress_pdf_pass(
            input_path, tmp_path, cfg["jpg_quality"], cfg["max_dim"], progress_cb=progress_cb, cancel_cb=cancel_cb
        )
    if tmp_size < before_bytes:
        tmp_path.replace(output_path)
        after_bytes = tmp_size
        already_optimal = False
    else:
        tmp_path.unlink(missing_ok=True)
        shutil.copyfile(input_path, output_path)
        after_bytes = before_bytes
        already_optimal = True

    meta = {
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "already_optimal": already_optimal,
    }
    if target_bytes is not None:
        meta["target_kb"] = int(target_kb)
        meta["target_met"] = after_bytes <= target_bytes
    return meta
