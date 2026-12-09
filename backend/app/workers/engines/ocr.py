import io
import os
import shutil
from pathlib import Path
from typing import Callable

import pikepdf
import pypdfium2 as pdfium
import pytesseract

from app.workers.engines.pdf_core import DocumentProcessingError

VALID_OCR_LANGS = {"eng", "tam", "eng+tam"}


def tessdata_config() -> str:
    local_tess = Path(__file__).resolve().parents[3] / "tessdata"
    if (local_tess / "eng.traineddata").exists():
        os.environ["TESSDATA_PREFIX"] = str(local_tess)
    return ""


def find_tesseract() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for win_path in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ):
        if win_path.exists():
            return str(win_path)
    return None


def ocr_pdf(
    input_path: Path,
    output_path: Path,
    language: str = "eng+tam",
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    tess = find_tesseract()
    if not tess:
        raise DocumentProcessingError("Tesseract OCR is not installed on this server.")
    pytesseract.pytesseract.tesseract_cmd = tess
    lang = language if language in VALID_OCR_LANGS else "eng+tam"

    try:
        doc = pdfium.PdfDocument(str(input_path))
    except Exception:
        raise DocumentProcessingError("Could not open PDF (it may be encrypted or damaged).")

    merged = pikepdf.Pdf.new()
    try:
        total = len(doc)
        if total == 0:
            raise DocumentProcessingError("PDF has no pages.")

        for idx in range(total):
            if cancel_cb and cancel_cb():
                raise DocumentProcessingError("Job was cancelled.")
            pil_img = doc[idx].render(scale=2.5).to_pil().convert("RGB")
            try:
                pdf_bytes = pytesseract.image_to_pdf_or_hocr(
                    pil_img, lang=lang, extension="pdf", config=tessdata_config()
                )
            except pytesseract.TesseractError:
                raise DocumentProcessingError(f"OCR failed (ensure '{lang}' language data is installed).")
            with pikepdf.open(io.BytesIO(pdf_bytes)) as ocr_page_pdf:
                merged.pages.extend(ocr_page_pdf.pages)

            if progress_cb:
                progress_cb(10 + int(((idx + 1) / total) * 85), f"OCR page {idx + 1} of {total}")

        merged.save(output_path)
        return {"pages": total, "language": lang}
    finally:
        merged.close()
        doc.close()
