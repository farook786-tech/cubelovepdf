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


def compress_image(
    input_path: Path,
    output_path: Path,
    mime_type: str,
    level: str = "medium",
    quality: int | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    cfg = _resolve_compress_cfg(level, quality)
    before_bytes = input_path.stat().st_size

    try:
        with Image.open(input_path) as img:
            if progress_cb:
                progress_cb(30, "Optimizing image")
            work = img.copy()
            if max(work.size) > cfg["max_dim"]:
                work.thumbnail((cfg["max_dim"], cfg["max_dim"]), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            if mime_type == "image/jpeg":
                if work.mode not in ("RGB", "L"):
                    work = work.convert("RGB")
                work.save(buf, format="JPEG", quality=cfg["jpg_quality"], optimize=True)
            elif mime_type == "image/png":
                if "custom_quality" in cfg:
                    if cfg["custom_quality"] < 80:
                        colors = max(32, min(256, int(cfg["custom_quality"] * 3.2)))
                        work = work.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors)
                elif level in ("medium", "high"):
                    colors = 256 if level == "medium" else 128
                    work = work.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors)
                work.save(buf, format="PNG", optimize=True, compress_level=9)
            elif mime_type == "image/webp":
                work.save(buf, format="WEBP", quality=cfg["webp_quality"], method=6)
            else:
                raise DocumentProcessingError("Unsupported image format for compression.")
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("Could not read image file; it may be damaged.")

    compressed_bytes = buf.getvalue()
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

    return {
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "already_optimal": already_optimal,
    }


def compress_pdf(
    input_path: Path,
    output_path: Path,
    level: str = "medium",
    quality: int | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    cfg = _resolve_compress_cfg(level, quality)
    before_bytes = input_path.stat().st_size
    tmp_path = output_path.with_suffix(".tmp.pdf")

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
                            if max(pil_img.size) > cfg["max_dim"]:
                                pil_img.thumbnail((cfg["max_dim"], cfg["max_dim"]), Image.Resampling.LANCZOS)
                            if pil_img.mode not in ("RGB", "L"):
                                pil_img = pil_img.convert("RGB")
                            jbuf = io.BytesIO()
                            pil_img.save(jbuf, format="JPEG", quality=cfg["jpg_quality"], optimize=True)
                            raw_jpeg = jbuf.getvalue()
                            if len(raw_jpeg) < len(bytes(obj.read_raw_bytes())):
                                obj.write(raw_jpeg, filter=pikepdf.Name("/DCTDecode"))
                                obj["/ColorSpace"] = pikepdf.Name("/DeviceRGB") if pil_img.mode == "RGB" else pikepdf.Name("/DeviceGray")
                                obj["/BitsPerComponent"] = 8
                                obj["/Width"] = pil_img.width
                                obj["/Height"] = pil_img.height
                        except Exception:
                            # Skip exotic color-space / mask images cleanly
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

    tmp_size = tmp_path.stat().st_size
    if tmp_size < before_bytes:
        tmp_path.replace(output_path)
        after_bytes = tmp_size
        already_optimal = False
    else:
        tmp_path.unlink(missing_ok=True)
        shutil.copyfile(input_path, output_path)
        after_bytes = before_bytes
        already_optimal = True

    return {
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "already_optimal": already_optimal,
    }
