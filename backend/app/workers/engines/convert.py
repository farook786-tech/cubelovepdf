from pathlib import Path
from typing import Callable
import zipfile

import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.pagesizes import A4, landscape, portrait
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.workers.engines.pdf_core import DocumentProcessingError


def images_to_pdf(
    image_paths: list[Path],
    output_path: Path,
    orientation: str = "portrait",
    margin_pt: int = 24,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    if not image_paths:
        raise DocumentProcessingError("Please upload at least one image.")

    page_size = landscape(A4) if orientation == "landscape" else portrait(A4)
    pw, ph = page_size
    margin = max(0, min(int(margin_pt), 100))
    c = canvas.Canvas(str(output_path), pagesize=page_size)

    for idx, img_path in enumerate(image_paths):
        try:
            with Image.open(img_path) as im:
                if im.mode in ("RGBA", "P"):
                    im = im.convert("RGB")
                iw, ih = im.size
                avail_w = max(10, pw - 2 * margin)
                avail_h = max(10, ph - 2 * margin)
                scale = min(avail_w / iw, avail_h / ih)
                draw_w = iw * scale
                draw_h = ih * scale
                x = (pw - draw_w) / 2
                y = (ph - draw_h) / 2
                c.drawImage(ImageReader(im), x, y, width=draw_w, height=draw_h)
                c.showPage()
        except Exception:
            raise DocumentProcessingError("One of the uploaded images is damaged or unreadable.")
        if progress_cb:
            progress_cb(10 + int(((idx + 1) / len(image_paths)) * 80), f"Added image {idx + 1} of {len(image_paths)}")

    c.save()
    return {"pages": len(image_paths)}


def pdf_to_jpg(
    input_path: Path,
    output_path: Path,
    quality: int = 85,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    q = max(20, min(int(quality), 95))
    try:
        doc = pdfium.PdfDocument(str(input_path))
    except Exception:
        raise DocumentProcessingError("Could not open PDF (it may be encrypted or damaged).")

    try:
        total = len(doc)
        if total == 0:
            raise DocumentProcessingError("PDF has no pages.")

        if total == 1:
            page = doc[0]
            pil_img = page.render(scale=2.0).to_pil().convert("RGB")
            pil_img.save(output_path, format="JPEG", quality=q, optimize=True)
            if progress_cb:
                progress_cb(90, "Rendered page 1 of 1")
            return {"pages": 1, "is_zip": False}

        tmp_dir = output_path.parent / f"jpg_{output_path.stem}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []
        try:
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for idx in range(total):
                    if cancel_cb and cancel_cb():
                        raise DocumentProcessingError("Job was cancelled.")
                    pil_img = doc[idx].render(scale=2.0).to_pil().convert("RGB")
                    img_file = tmp_dir / f"page_{idx + 1:03d}.jpg"
                    pil_img.save(img_file, format="JPEG", quality=q, optimize=True)
                    created.append(img_file)
                    zf.write(img_file, arcname=img_file.name)
                    if progress_cb:
                        progress_cb(10 + int(((idx + 1) / total) * 85), f"Rendered page {idx + 1} of {total}")
        finally:
            for p in created:
                p.unlink(missing_ok=True)
            tmp_dir.rmdir()
        return {"pages": total, "is_zip": True}
    finally:
        doc.close()
