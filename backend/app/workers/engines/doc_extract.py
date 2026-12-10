import statistics
from pathlib import Path
from typing import Callable

import openpyxl
import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from docx import Document

from app.workers.engines.ocr import find_tesseract
from app.workers.engines.pdf_core import DocumentProcessingError


def pdf_to_word(
    input_path: Path,
    output_path: Path,
    progress_cb: Callable[[int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict:
    doc = Document()
    tables_count = 0
    paragraphs_count = 0

    try:
        with pdfplumber.open(input_path) as pdf:
            total = len(pdf.pages)
            if total == 0:
                raise DocumentProcessingError("PDF has no pages.")

            for p_idx, page in enumerate(pdf.pages):
                if cancel_cb and cancel_cb():
                    raise DocumentProcessingError("Job was cancelled.")

                if p_idx > 0:
                    doc.add_page_break()

                words = page.extract_words(extra_attrs=["size"]) or []
                sizes = [float(w["size"]) for w in words if w.get("size")]
                median_size = statistics.median(sizes) if sizes else 11.0

                # Group words into visual lines by top coordinate
                lines: list[list[dict]] = []
                for w in sorted(words, key=lambda item: (round(float(item["top"]), 1), float(item["x0"]))):
                    if not lines or abs(float(w["top"]) - float(lines[-1][0]["top"])) > 4.0:
                        lines.append([w])
                    else:
                        lines[-1].append(w)

                for line in lines:
                    line_text = " ".join(w["text"] for w in sorted(line, key=lambda x: float(x["x0"]))).strip()
                    if not line_text:
                        continue
                    avg_size = sum(float(w.get("size", median_size)) for w in line) / len(line)
                    if avg_size >= median_size * 1.25 and len(line_text) < 120:
                        doc.add_heading(line_text, level=2)
                    else:
                        doc.add_paragraph(line_text)
                    paragraphs_count += 1

                extracted_tables = page.extract_tables() or []
                for tbl in extracted_tables:
                    if not tbl:
                        continue
                    max_cols = max((len(r) for r in tbl), default=0)
                    if max_cols == 0:
                        continue
                    word_tbl = doc.add_table(rows=len(tbl), cols=max_cols)
                    word_tbl.style = "Table Grid"
                    for r_idx, row in enumerate(tbl):
                        for c_idx in range(max_cols):
                            val = row[c_idx] if c_idx < len(row) and row[c_idx] is not None else ""
                            word_tbl.cell(r_idx, c_idx).text = str(val).strip()
                    tables_count += 1

                if progress_cb:
                    progress_cb(10 + int(((p_idx + 1) / total) * 85), f"Converted page {p_idx + 1} of {total}")
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("Could not convert PDF to Word; the file may be encrypted or damaged.")

    doc.save(str(output_path))
    return {"paragraphs": paragraphs_count, "tables": tables_count}


def _ocr_tables_from_scanned_pdf(input_path: Path) -> list[list[list[str]]]:
    tess = find_tesseract()
    if not tess:
        return []
    pytesseract.pytesseract.tesseract_cmd = tess
    tables: list[list[list[str]]] = []
    doc = pdfium.PdfDocument(str(input_path))
    try:
        for idx in range(len(doc)):
            pil_img = doc[idx].render(scale=2.0).to_pil().convert("RGB")
            data = pytesseract.image_to_data(pil_img, lang="eng", output_type=pytesseract.Output.DICT)
            rows_map: dict[tuple[int, int], list[tuple[int, str]]] = {}
            n = len(data["text"])
            for i in range(n):
                txt = (data["text"][i] or "").strip()
                if not txt:
                    continue
                key = (int(data["block_num"][i]), int(data["line_num"][i]))
                rows_map.setdefault(key, []).append((int(data["left"][i]), txt))
            if rows_map:
                table_rows: list[list[str]] = []
                for key in sorted(rows_map.keys()):
                    cells = [t for _, t in sorted(rows_map[key], key=lambda x: x[0])]
                    table_rows.append(cells)
                if table_rows:
                    tables.append(table_rows)
    finally:
        doc.close()
    return tables


def _borderless_tables(input_path: Path) -> list[list[list[str]]]:
    found: list[list[list[str]]] = []
    strategy = {"vertical_strategy": "text", "horizontal_strategy": "text", "min_words_vertical": 3}
    with pdfplumber.open(input_path) as pdf:
        for page in pdf.pages:
            words = page.extract_words()
            for t in page.find_tables(strategy):
                # In a real table columns are separated by empty space; in a paragraph an edge cuts through words
                x0, top, x1, bottom = t.bbox
                edges = sorted({round(c[0], 1) for c in t.cells if c[0] > x0 + 1})
                inside = [w for w in words if w["top"] >= top - 1 and w["bottom"] <= bottom + 1]
                if any(w["x0"] < e - 1 and w["x1"] > e + 1 for e in edges for w in inside):
                    continue
                rows = [[str(c).strip() if c else "" for c in row] for row in t.extract()]
                rows = [r for r in rows if sum(1 for c in r if c) >= 2]
                # At least 3 rows, and 2 columns filled in most rows
                cols = [i for i in range(max((len(r) for r in rows), default=0)) if sum(1 for r in rows if i < len(r) and r[i]) >= len(rows) * 0.6]
                if len(rows) >= 3 and len(cols) >= 2:
                    found.append(rows)
    return found


def pdf_to_excel(
    input_path: Path,
    output_path: Path,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict:
    wb = openpyxl.Workbook()
    # Remove default sheet once we add extracted tables
    default_ws = wb.active
    sheet_count = 0
    used_ocr = False
    has_any_text = False

    try:
        with pdfplumber.open(input_path) as pdf:
            total = len(pdf.pages)
            for p_idx, page in enumerate(pdf.pages):
                if (page.extract_text() or "").strip():
                    has_any_text = True
                tables = page.extract_tables() or []
                for t_idx, tbl in enumerate(tables):
                    if not tbl:
                        continue
                    sheet_count += 1
                    ws = wb.create_sheet(title=f"Table_{sheet_count}")
                    for row in tbl:
                        ws.append([str(c).strip() if c is not None else "" for c in row])
                if progress_cb and total > 0:
                    progress_cb(10 + int(((p_idx + 1) / total) * 65), f"Scanned page {p_idx + 1} of {total}")
    except Exception:
        raise DocumentProcessingError("Could not read PDF (it may be encrypted or damaged).")

    used_text_layout = False
    if sheet_count == 0 and has_any_text:
        # No ruled tables: look for columns lined up by text position
        for tbl in _borderless_tables(input_path):
            sheet_count += 1
            ws = wb.create_sheet(title=f"Table_{sheet_count}")
            for row in tbl:
                ws.append(row)
        used_text_layout = sheet_count > 0

    if sheet_count == 0 and not has_any_text:
        if progress_cb:
            progress_cb(80, "Scanned PDF detected; running OCR table fallback")
        ocr_tables = _ocr_tables_from_scanned_pdf(input_path)
        for tbl in ocr_tables:
            sheet_count += 1
            ws = wb.create_sheet(title=f"OCR_Table_{sheet_count}")
            for row in tbl:
                ws.append(row)
        used_ocr = bool(ocr_tables)

    if sheet_count == 0:
        raise DocumentProcessingError("No tables were found in this PDF.")

    wb.remove(default_ws)
    wb.save(str(output_path))
    wb.close()

    meta: dict = {"sheets": sheet_count, "used_ocr": used_ocr}
    if used_text_layout:
        meta["warning"] = "These tables have no border lines, so columns were found by text position. Please check the result."
    if used_ocr:
        meta["warning"] = "Scanned PDF detected: tables were extracted using OCR and results need checking."
    return meta
