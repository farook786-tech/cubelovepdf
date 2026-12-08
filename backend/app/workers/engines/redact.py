import io
from pathlib import Path
from typing import Callable

import pikepdf
import pypdfium2 as pdfium
from PIL import ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.workers.engines.pdf_core import DocumentProcessingError, open_pdf_safe


def redact_pdf(
    input_path: Path,
    output_path: Path,
    boxes: list[dict],
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    """
    Permanently redact regions by rasterizing each affected page with opaque black boxes
    and replacing the page with the flattened image so underlying text cannot be recovered.
    boxes: list of {'page': int (1-based), 'x': float, 'y': float, 'width': float, 'height': float}
    """
    if not boxes:
        raise DocumentProcessingError("Draw at least one redaction box before processing.")

    by_page: dict[int, list[dict]] = {}
    for b in boxes:
        p = int(b.get("page", 1))
        by_page.setdefault(p, []).append(b)

    try:
        fium_doc = pdfium.PdfDocument(str(input_path))
    except Exception:
        raise DocumentProcessingError("Could not open PDF for redaction.")

    try:
        with open_pdf_safe(input_path) as pdf:
            total = len(pdf.pages)
            redacted_pages = 0

            for page_num, page_boxes in by_page.items():
                if page_num < 1 or page_num > total:
                    raise DocumentProcessingError(f"Redaction page {page_num} is out of range.")

                idx = page_num - 1
                mb = [float(v) for v in pdf.pages[idx].MediaBox]
                pw = mb[2] - mb[0]
                ph = mb[3] - mb[1]

                # Rasterize page at ~180 DPI
                pil_img = fium_doc[idx].render(scale=2.5).to_pil().convert("RGB")
                iw, ih = pil_img.size
                draw = ImageDraw.Draw(pil_img)
                for b in page_boxes:
                    x0 = max(0, int(float(b["x"]) * iw))
                    y0 = max(0, int(float(b["y"]) * ih))
                    x1 = min(iw, int((float(b["x"]) + float(b["width"])) * iw))
                    y1 = min(ih, int((float(b["y"]) + float(b["height"])) * ih))
                    draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))

                # Build single rasterized PDF page with zero text objects
                buf = io.BytesIO()
                c = canvas.Canvas(buf, pagesize=(pw, ph))
                c.drawImage(ImageReader(pil_img), 0, 0, width=pw, height=ph)
                c.showPage()
                c.save()

                with pikepdf.open(io.BytesIO(buf.getvalue())) as raster_pdf:
                    pdf.pages[idx] = raster_pdf.pages[0]

                redacted_pages += 1
                if progress_cb:
                    progress_cb(15 + int((redacted_pages / len(by_page)) * 75), f"Redacted page {page_num}")

            # Remove metadata, annotations, attachments, and bookmarks that could leak redacted text
            for k in list(pdf.docinfo.keys()):
                del pdf.docinfo[k]
            if "/Metadata" in pdf.Root:
                del pdf.Root["/Metadata"]
            if "/Outlines" in pdf.Root:
                del pdf.Root["/Outlines"]
            if "/AF" in pdf.Root:
                del pdf.Root["/AF"]
            if "/Names" in pdf.Root and "/EmbeddedFiles" in pdf.Root["/Names"]:
                del pdf.Root["/Names"]["/EmbeddedFiles"]
            for page in pdf.pages:
                if "/Annots" in page:
                    del page["/Annots"]
                if "/AF" in page:
                    del page["/AF"]

            pdf.remove_unreferenced_resources()
            pdf.save(output_path)
            return {
                "redacted_pages": redacted_pages,
                "redaction_boxes": len(boxes),
                "metadata_stripped": True,
            }
    finally:
        fium_doc.close()
