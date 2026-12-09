import base64
import io
from pathlib import Path
from typing import Callable

import pikepdf
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.workers.engines.pdf_core import DocumentProcessingError, open_pdf_safe


def _hex_to_rgb(color: str) -> tuple[float, float, float]:
    try:
        c = HexColor(color)
        return (c.red, c.green, c.blue)
    except Exception:
        return (0.0, 0.0, 0.0)


def _stamp_overlay(base_page: pikepdf.Page, overlay_bytes: bytes) -> None:
    with pikepdf.open(io.BytesIO(overlay_bytes)) as ov_pdf:
        ov_page = ov_pdf.pages[0]
        base_page.add_overlay(ov_page)


def add_page_numbers(
    input_path: Path,
    output_path: Path,
    position: str = "bottom-center",
    fmt: str = "1",
    start_number: int = 1,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    with open_pdf_safe(input_path) as pdf:
        total = len(pdf.pages)
        for idx, page in enumerate(pdf.pages):
            mb = [float(v) for v in page.MediaBox]
            pw = mb[2] - mb[0]
            ph = mb[3] - mb[1]
            num = start_number + idx
            total_disp = start_number + total - 1

            if fmt == "page_n":
                label = f"Page {num}"
            elif fmt == "n_of_total":
                label = f"{num} / {total_disp}"
            elif fmt == "page_n_of_total":
                label = f"Page {num} of {total_disp}"
            else:
                label = str(num)

            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(pw, ph))
            c.setFont("Helvetica", 11)
            c.setFillColorRGB(0.15, 0.15, 0.15)

            margin = 28
            y = margin if position.startswith("bottom") else ph - margin - 6
            if position.endswith("left"):
                c.drawString(margin, y, label)
            elif position.endswith("right"):
                c.drawRightString(pw - margin, y, label)
            else:
                c.drawCentredString(pw / 2, y, label)
            c.save()

            _stamp_overlay(page, buf.getvalue())
            if progress_cb and total > 0:
                progress_cb(10 + int(((idx + 1) / total) * 80), f"Numbered page {idx + 1} of {total}")

        pdf.save(output_path)
    return {"pages": total}


def add_watermark(
    input_path: Path,
    output_path: Path,
    text: str = "CONFIDENTIAL",
    image_path: Path | None = None,
    opacity: float = 0.25,
    angle: float = 45.0,
    position: str = "center",
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    alpha = max(0.05, min(float(opacity), 1.0))
    rot = float(angle)
    wm_img: Image.Image | None = None
    if image_path is not None:
        try:
            wm_img = Image.open(image_path).convert("RGBA")
        except Exception:
            raise DocumentProcessingError("Could not read watermark image.")

    with open_pdf_safe(input_path) as pdf:
        total = len(pdf.pages)
        for idx, page in enumerate(pdf.pages):
            mb = [float(v) for v in page.MediaBox]
            pw = mb[2] - mb[0]
            ph = mb[3] - mb[1]

            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(pw, ph))
            c.saveState()
            c.setFillAlpha(alpha)
            c.setStrokeAlpha(alpha)

            cx, cy = pw / 2, ph / 2
            if position == "top-left":
                cx, cy = pw * 0.25, ph * 0.78
            elif position == "top-right":
                cx, cy = pw * 0.75, ph * 0.78
            elif position == "bottom-left":
                cx, cy = pw * 0.25, ph * 0.22
            elif position == "bottom-right":
                cx, cy = pw * 0.75, ph * 0.22

            c.translate(cx, cy)
            c.rotate(rot)

            if wm_img is not None:
                target_w = min(pw * 0.45, wm_img.width)
                target_h = target_w * (wm_img.height / max(1, wm_img.width))
                c.drawImage(
                    ImageReader(wm_img),
                    -target_w / 2,
                    -target_h / 2,
                    width=target_w,
                    height=target_h,
                    mask="auto",
                )
            else:
                c.setFont("Helvetica-Bold", 42)
                c.setFillColorRGB(0.25, 0.25, 0.25)
                c.drawCentredString(0, -14, text or "CONFIDENTIAL")

            c.restoreState()
            c.save()
            _stamp_overlay(page, buf.getvalue())
            if progress_cb and total > 0:
                progress_cb(10 + int(((idx + 1) / total) * 80), f"Watermarked page {idx + 1} of {total}")

        pdf.save(output_path)
    return {"pages": total}


def apply_edit_annotations(
    input_path: Path,
    output_path: Path,
    items: list[dict],
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    by_page: dict[int, list[dict]] = {}
    for item in items:
        p = int(item.get("page", 1))
        by_page.setdefault(p, []).append(item)

    with open_pdf_safe(input_path) as pdf:
        total = len(pdf.pages)
        for idx, page in enumerate(pdf.pages):
            page_num = idx + 1
            page_items = by_page.get(page_num)
            if not page_items:
                continue

            mb = [float(v) for v in page.MediaBox]
            pw = mb[2] - mb[0]
            ph = mb[3] - mb[1]

            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(pw, ph))
            page_pil = None

            for item in page_items:
                kind = item.get("type")
                raw_color = str(item.get("color", "#111827"))
                r, g, b = _hex_to_rgb("#ffffff" if raw_color == "auto" else raw_color)
                c.saveState()
                if kind == "text":
                    x = float(item.get("x", 0.1)) * pw
                    y = ph - float(item.get("y", 0.1)) * ph
                    font_size = max(6, min(float(item.get("fontSize", 16)), 96))
                    c.setFont("Helvetica", font_size)
                    c.setFillColorRGB(r, g, b)
                    c.drawString(x, y - font_size, str(item.get("text", "")))
                elif kind == "erase":
                    nx = float(item.get("x", 0.1))
                    ny = float(item.get("y", 0.1))
                    nw = float(item.get("width", 0.2))
                    nh = float(item.get("height", 0.05))
                    if raw_color == "auto" or bool(item.get("auto_bg", False)):
                        if page_pil is None:
                            try:
                                import pypdfium2 as pdfium
                                from app.workers.engines.edit_text import sample_page_bg_rgb

                                fdoc = pdfium.PdfDocument(str(input_path))
                                page_pil = fdoc[idx].render(scale=1.5).to_pil().convert("RGB")
                                fdoc.close()
                            except Exception:
                                page_pil = None
                        if page_pil is not None:
                            from app.workers.engines.edit_text import sample_page_bg_rgb
                            r, g, b = sample_page_bg_rgb(page_pil, nx, ny, nw, nh)
                    x = nx * pw
                    w = nw * pw
                    h = nh * ph
                    y = ph - (ny * ph + h)
                    c.setFillColorRGB(r, g, b)
                    c.rect(x, y, w, h, stroke=0, fill=1)
                elif kind in ("rect", "highlight"):
                    x = float(item.get("x", 0.1)) * pw
                    w = float(item.get("width", 0.2)) * pw
                    h = float(item.get("height", 0.05)) * ph
                    y = ph - (float(item.get("y", 0.1)) * ph + h)
                    if kind == "highlight":
                        c.setFillAlpha(0.35)
                        c.setFillColorRGB(r, g, b)
                        c.rect(x, y, w, h, stroke=0, fill=1)
                    else:
                        c.setStrokeColorRGB(r, g, b)
                        c.setLineWidth(2)
                        c.rect(x, y, w, h, stroke=1, fill=0)
                elif kind == "circle":
                    x = float(item.get("x", 0.1)) * pw
                    w = float(item.get("width", 0.15)) * pw
                    h = float(item.get("height", 0.15)) * ph
                    y = ph - (float(item.get("y", 0.1)) * ph + h)
                    c.setStrokeColorRGB(r, g, b)
                    c.setLineWidth(2)
                    c.ellipse(x, y, x + w, y + h, stroke=1, fill=0)
                elif kind == "draw":
                    pts = item.get("points", [])
                    if len(pts) >= 2:
                        c.setStrokeColorRGB(r, g, b)
                        c.setLineWidth(max(1, min(float(item.get("lineWidth", 2.5)), 15)))
                        p_obj = c.beginPath()
                        p_obj.moveTo(float(pts[0][0]) * pw, ph - float(pts[0][1]) * ph)
                        for pt in pts[1:]:
                            p_obj.lineTo(float(pt[0]) * pw, ph - float(pt[1]) * ph)
                        c.drawPath(p_obj, stroke=1, fill=0)
                elif kind == "image":
                    data_url = str(item.get("dataUrl", ""))
                    if "," in data_url:
                        b64 = data_url.split(",", 1)[1]
                        raw_img = base64.b64decode(b64)
                        im = Image.open(io.BytesIO(raw_img))
                        x = float(item.get("x", 0.1)) * pw
                        w = float(item.get("width", 0.2)) * pw
                        h = float(item.get("height", 0.2)) * ph
                        y = ph - (float(item.get("y", 0.1)) * ph + h)
                        c.drawImage(ImageReader(im), x, y, width=w, height=h, mask="auto")
                c.restoreState()

            c.save()
            _stamp_overlay(page, buf.getvalue())
            if progress_cb and total > 0:
                progress_cb(15 + int(((idx + 1) / total) * 75), f"Annotated page {page_num}")

        pdf.save(output_path)
    return {"annotated_items": len(items)}
