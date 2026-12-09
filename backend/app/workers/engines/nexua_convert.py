import csv
import html
import io
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable

import docx
import mammoth
import markdown as md_lib
import openpyxl
import pdfplumber
import pypdfium2 as pdfium
import xlrd
from bs4 import BeautifulSoup
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.util import Inches
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from striprtf.striprtf import rtf_to_text

from app.workers.engines.pdf_core import DocumentProcessingError


def _write_text_pdf(text: str, output_path: Path, title: str = "Document") -> None:
    doc = SimpleDocTemplate(str(output_path), pagesize=A4, title=title)
    styles = getSampleStyleSheet()
    story = []
    for line in text.splitlines():
        clean = line.strip()
        if not clean:
            story.append(Spacer(1, 8))
        else:
            story.append(Paragraph(html.escape(clean), styles["Normal"]))
            story.append(Spacer(1, 4))
    if not story:
        story.append(Paragraph(" ", styles["Normal"]))
    doc.build(story)


def _convert_image_format(input_path: Path, output_path: Path, target_fmt: str, quality: int = 90) -> dict[str, Any]:
    try:
        with Image.open(input_path) as raw:
            img = ImageOps.exif_transpose(raw)
            if target_fmt == "JPEG":
                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
                    img = Image.alpha_composite(bg, img.convert("RGBA")).convert("RGB")
                elif img.mode != "RGB":
                    img = img.convert("RGB")
                img.save(output_path, format="JPEG", quality=quality, optimize=True)
            elif target_fmt == "PNG":
                img.save(output_path, format="PNG", optimize=True)
            elif target_fmt == "WEBP":
                img.save(output_path, format="WEBP", quality=quality, method=6)
            elif target_fmt == "ICO":
                ico = img.convert("RGBA")
                ico.save(output_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
            else:
                raise DocumentProcessingError(f"Unsupported image format: {target_fmt}")
            return {"width": img.width, "height": img.height, "format": target_fmt}
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("Could not read or convert image file.")


def _resize_image(input_path: Path, output_path: Path, width: int, height: int) -> tuple[Path, str, str, dict[str, Any]]:
    try:
        with Image.open(input_path) as raw:
            img = ImageOps.exif_transpose(raw)
            w = max(1, min(int(width), 12000))
            h = max(1, min(int(height), 12000))
            resized = img.resize((w, h), Image.Resampling.LANCZOS)
            fmt = (raw.format or "PNG").upper()
            ext_map = {"JPEG": (".jpg", "image/jpeg"), "PNG": (".png", "image/png"), "WEBP": (".webp", "image/webp")}
            ext, mime = ext_map.get(fmt, (".png", "image/png"))
            out_file = output_path.with_suffix(ext)
            if fmt == "JPEG" and resized.mode != "RGB":
                resized = resized.convert("RGB")
            resized.save(out_file, format=fmt if fmt in ext_map else "PNG")
            return out_file, ext, mime, {"width": w, "height": h}
    except Exception:
        raise DocumentProcessingError("Could not resize image file.")


def _pdf_to_png(input_path: Path, output_path: Path, cancel_cb: Callable[[], bool] | None = None) -> tuple[Path, str, str, str, dict[str, Any]]:
    try:
        doc = pdfium.PdfDocument(str(input_path))
    except Exception:
        raise DocumentProcessingError("Could not open PDF (it may be encrypted or damaged).")
    try:
        total = len(doc)
        if total == 0:
            raise DocumentProcessingError("PDF has no pages.")
        if total == 1:
            out_file = output_path.with_suffix(".png")
            doc[0].render(scale=2.0).to_pil().save(out_file, format="PNG", optimize=True)
            return out_file, ".png", "image/png", "page_1.png", {"pages": 1}
        zip_file = output_path.with_suffix(".zip")
        with zipfile.ZipFile(zip_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx in range(total):
                if cancel_cb and cancel_cb():
                    raise DocumentProcessingError("Job was cancelled.")
                buf = io.BytesIO()
                doc[idx].render(scale=2.0).to_pil().save(buf, format="PNG", optimize=True)
                zf.writestr(f"page_{idx + 1:03d}.png", buf.getvalue())
        return zip_file, ".zip", "application/zip", "pages_png.zip", {"pages": total}
    finally:
        doc.close()


def _pdf_to_text_family(input_path: Path, output_path: Path, kind: str) -> dict[str, Any]:
    pages_txt: list[str] = []
    try:
        with pdfplumber.open(input_path) as pdf:
            for p in pdf.pages:
                pages_txt.append((p.extract_text() or "").strip())
    except Exception:
        raise DocumentProcessingError("Could not read PDF text (it may be encrypted or damaged).")

    if kind == "txt":
        output_path.write_text("\n\n".join(pages_txt), encoding="utf-8")
    elif kind == "md":
        md_blocks = [f"## Page {i + 1}\n\n{txt}" for i, txt in enumerate(pages_txt)]
        output_path.write_text("\n\n---\n\n".join(md_blocks), encoding="utf-8")
    elif kind == "html":
        sections = []
        for i, txt in enumerate(pages_txt):
            paras = "".join(f"<p>{html.escape(line)}</p>" for line in txt.splitlines() if line.strip())
            sections.append(f"<section><h2>Page {i + 1}</h2>{paras}</section>")
        body = "\n".join(sections)
        output_path.write_text(f"<!doctype html><html><meta charset='utf-8'><body>{body}</body></html>", encoding="utf-8")
    return {"pages": len(pages_txt)}


def _pdf_to_pptx(input_path: Path, output_path: Path) -> dict[str, Any]:
    try:
        doc = pdfium.PdfDocument(str(input_path))
    except Exception:
        raise DocumentProcessingError("Could not open PDF for PowerPoint conversion.")
    try:
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        blank = prs.slide_layouts[6]
        for idx in range(len(doc)):
            slide = prs.slides.add_slide(blank)
            buf = io.BytesIO()
            doc[idx].render(scale=2.0).to_pil().save(buf, format="PNG")
            buf.seek(0)
            slide.shapes.add_picture(buf, Inches(0), Inches(0), width=prs.slide_width, height=prs.slide_height)
        prs.save(str(output_path))
        return {"slides": len(doc)}
    finally:
        doc.close()


def _csv_rows(input_path: Path) -> list[list[str]]:
    raw = input_path.read_text(encoding="utf-8", errors="replace")
    return list(csv.reader(io.StringIO(raw)))


def _xlsx_to_rows(input_path: Path) -> list[list[Any]]:
    wb = openpyxl.load_workbook(input_path, data_only=True)
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return rows


def run_nexua_conversion(
    tool: str,
    input_path: Path,
    output_path: Path,
    options: dict[str, Any],
    cancel_cb: Callable[[], bool] | None = None,
) -> tuple[Path, str, str, str, dict[str, Any]]:
    """
    Execute any merged CubeNexua conversion tool (zero AGPL).
    Returns (final_path, out_ext, out_mime, out_display_name, meta).
    """
    q = max(20, min(int(options.get("quality", 90)), 95))

    # 1. Image format conversions
    img_targets = {
        "jpg_to_png": ("PNG", ".png", "image/png"),
        "png_to_jpg": ("JPEG", ".jpg", "image/jpeg"),
        "jpg_to_webp": ("WEBP", ".webp", "image/webp"),
        "png_to_webp": ("WEBP", ".webp", "image/webp"),
        "webp_to_jpg": ("JPEG", ".jpg", "image/jpeg"),
        "webp_to_png": ("PNG", ".png", "image/png"),
        "png_to_ico": ("ICO", ".ico", "image/x-icon"),
        "tiff_to_jpg": ("JPEG", ".jpg", "image/jpeg"),
        "avif_to_jpg": ("JPEG", ".jpg", "image/jpeg"),
    }
    if tool in img_targets:
        pil_fmt, ext, mime = img_targets[tool]
        final = output_path.with_suffix(ext)
        meta = _convert_image_format(input_path, final, pil_fmt, quality=q)
        return final, ext, mime, f"converted{ext}", meta

    if tool == "resize_image":
        final, ext, mime, meta = _resize_image(
            input_path, output_path, int(options.get("width", 1024)), int(options.get("height", 1024))
        )
        return final, ext, mime, f"resized{ext}", meta

    # 2. PDF conversions (non-AGPL)
    if tool == "pdf_to_png":
        return _pdf_to_png(input_path, output_path, cancel_cb=cancel_cb)
    if tool == "pdf_to_txt":
        final = output_path.with_suffix(".txt")
        meta = _pdf_to_text_family(input_path, final, "txt")
        return final, ".txt", "text/plain", "extracted.txt", meta
    if tool == "pdf_to_markdown":
        final = output_path.with_suffix(".md")
        meta = _pdf_to_text_family(input_path, final, "md")
        return final, ".md", "text/markdown", "extracted.md", meta
    if tool == "pdf_to_html":
        final = output_path.with_suffix(".html")
        meta = _pdf_to_text_family(input_path, final, "html")
        return final, ".html", "text/html", "converted.html", meta
    if tool == "pdf_to_pptx":
        final = output_path.with_suffix(".pptx")
        meta = _pdf_to_pptx(input_path, final)
        return final, ".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "slides.pptx", meta

    # 3. Document conversions
    if tool == "docx_to_txt":
        d = docx.Document(str(input_path))
        txt = "\n\n".join(p.text for p in d.paragraphs if p.text.strip())
        final = output_path.with_suffix(".txt")
        final.write_text(txt, encoding="utf-8")
        return final, ".txt", "text/plain", "document.txt", {"paragraphs": len(d.paragraphs)}
    if tool == "docx_to_html":
        with open(input_path, "rb") as f:
            res = mammoth.convert_to_html(f)
        final = output_path.with_suffix(".html")
        final.write_text(f"<!doctype html><html><meta charset='utf-8'><body>{res.value}</body></html>", encoding="utf-8")
        return final, ".html", "text/html", "document.html", {}
    if tool == "txt_to_pdf":
        final = output_path.with_suffix(".pdf")
        _write_text_pdf(input_path.read_text(encoding="utf-8", errors="replace"), final)
        return final, ".pdf", "application/pdf", "document.pdf", {}
    if tool == "txt_to_docx":
        d = docx.Document()
        for line in input_path.read_text(encoding="utf-8", errors="replace").splitlines():
            d.add_paragraph(line)
        final = output_path.with_suffix(".docx")
        d.save(str(final))
        return final, ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document.docx", {}
    if tool == "markdown_to_docx":
        html_str = md_lib.markdown(input_path.read_text(encoding="utf-8", errors="replace"))
        soup = BeautifulSoup(html_str, "html.parser")
        d = docx.Document()
        for el in soup.find_all(["h1", "h2", "h3", "p", "li"]):
            if el.name.startswith("h"):
                d.add_heading(el.get_text(), level=int(el.name[1]))
            else:
                d.add_paragraph(el.get_text())
        final = output_path.with_suffix(".docx")
        d.save(str(final))
        return final, ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document.docx", {}
    if tool == "html_to_docx":
        soup = BeautifulSoup(input_path.read_text(encoding="utf-8", errors="replace"), "html.parser")
        d = docx.Document()
        for el in soup.find_all(["h1", "h2", "h3", "p", "li"]):
            if el.name.startswith("h"):
                d.add_heading(el.get_text(), level=int(el.name[1]))
            else:
                d.add_paragraph(el.get_text())
        final = output_path.with_suffix(".docx")
        d.save(str(final))
        return final, ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document.docx", {}
    if tool == "html_to_pdf":
        soup = BeautifulSoup(input_path.read_text(encoding="utf-8", errors="replace"), "html.parser")
        final = output_path.with_suffix(".pdf")
        _write_text_pdf(soup.get_text("\n"), final)
        return final, ".pdf", "application/pdf", "page.pdf", {}
    if tool == "rtf_to_pdf":
        plain = rtf_to_text(input_path.read_text(encoding="utf-8", errors="replace"))
        final = output_path.with_suffix(".pdf")
        _write_text_pdf(plain, final)
        return final, ".pdf", "application/pdf", "document.pdf", {}

    # 4. Spreadsheet conversions
    if tool == "xlsx_to_csv":
        rows = _xlsx_to_rows(input_path)
        buf = io.StringIO()
        csv.writer(buf).writerows([["" if v is None else v for v in r] for r in rows])
        final = output_path.with_suffix(".csv")
        final.write_text(buf.getvalue(), encoding="utf-8")
        return final, ".csv", "text/csv", "sheet.csv", {"rows": len(rows)}
    if tool == "csv_to_xlsx":
        rows = _csv_rows(input_path)
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in rows:
            ws.append(r)
        final = output_path.with_suffix(".xlsx")
        wb.save(final)
        wb.close()
        return final, ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "sheet.xlsx", {"rows": len(rows)}
    if tool == "xls_to_xlsx":
        book = xlrd.open_workbook(str(input_path))
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for sname in book.sheet_names():
            sh = book.sheet_by_name(sname)
            ws = wb.create_sheet(title=sname[:31])
            for r_idx in range(sh.nrows):
                ws.append(sh.row_values(r_idx))
        final = output_path.with_suffix(".xlsx")
        wb.save(final)
        wb.close()
        return final, ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "workbook.xlsx", {"sheets": len(book.sheet_names())}
    if tool == "csv_to_pdf":
        rows = _csv_rows(input_path)
        final = output_path.with_suffix(".pdf")
        doc = SimpleDocTemplate(str(final), pagesize=A4)
        tbl = Table(rows or [[""]])
        tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
        doc.build([tbl])
        return final, ".pdf", "application/pdf", "table.pdf", {"rows": len(rows)}
    if tool == "xlsx_to_html":
        rows = _xlsx_to_rows(input_path)
        trs = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(c if c is not None else ''))}</td>" for c in r) + "</tr>"
            for r in rows
        )
        final = output_path.with_suffix(".html")
        final.write_text(f"<!doctype html><html><meta charset='utf-8'><body><table border='1'>{trs}</table></body></html>", encoding="utf-8")
        return final, ".html", "text/html", "sheet.html", {"rows": len(rows)}
    if tool == "xlsx_to_json":
        rows = _xlsx_to_rows(input_path)
        if rows:
            headers = [str(h if h is not None else f"col_{i}") for i, h in enumerate(rows[0])]
            data = [dict(zip(headers, r)) for r in rows[1:]]
        else:
            data = []
        final = output_path.with_suffix(".json")
        final.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        return final, ".json", "application/json", "sheet.json", {"records": len(data)}
    if tool == "json_to_xlsx":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            data = [data]
        headers = list(data[0].keys()) if data and isinstance(data[0], dict) else ["value"]
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(headers)
        for item in data:
            if isinstance(item, dict):
                ws.append([item.get(h, "") for h in headers])
            else:
                ws.append([item])
        final = output_path.with_suffix(".xlsx")
        wb.save(final)
        wb.close()
        return final, ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "data.xlsx", {"rows": len(data)}

    # 5. Web & Data conversions
    if tool == "json_to_csv":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            data = [data]
        headers = list(data[0].keys()) if data and isinstance(data[0], dict) else ["value"]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(headers)
        for item in data:
            w.writerow([item.get(h, "") for h in headers] if isinstance(item, dict) else [item])
        final = output_path.with_suffix(".csv")
        final.write_text(buf.getvalue(), encoding="utf-8")
        return final, ".csv", "text/csv", "data.csv", {"rows": len(data)}
    if tool == "csv_to_json":
        raw = input_path.read_text(encoding="utf-8", errors="replace")
        records = list(csv.DictReader(io.StringIO(raw)))
        final = output_path.with_suffix(".json")
        final.write_text(json.dumps(records, indent=2), encoding="utf-8")
        return final, ".json", "application/json", "data.json", {"records": len(records)}
    if tool == "xml_to_json":
        root = ET.fromstring(input_path.read_text(encoding="utf-8", errors="replace"))
        def _el_to_dict(el: ET.Element) -> Any:
            children = list(el)
            if not children:
                return el.text or ""
            res: dict[str, Any] = {}
            for ch in children:
                val = _el_to_dict(ch)
                if ch.tag in res:
                    if not isinstance(res[ch.tag], list):
                        res[ch.tag] = [res[ch.tag]]
                    res[ch.tag].append(val)
                else:
                    res[ch.tag] = val
            return res
        final = output_path.with_suffix(".json")
        final.write_text(json.dumps({root.tag: _el_to_dict(root)}, indent=2), encoding="utf-8")
        return final, ".json", "application/json", "data.json", {}
    if tool == "json_to_xml":
        data = json.loads(input_path.read_text(encoding="utf-8"))
        root = ET.Element("root")
        def _build(parent: ET.Element, obj: Any) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    child = ET.SubElement(parent, str(k).replace(" ", "_"))
                    _build(child, v)
            elif isinstance(obj, list):
                for item in obj:
                    child = ET.SubElement(parent, "item")
                    _build(child, item)
            else:
                parent.text = str(obj)
        _build(root, data)
        final = output_path.with_suffix(".xml")
        final.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")
        return final, ".xml", "application/xml", "data.xml", {}
    if tool == "md_to_html":
        body = md_lib.markdown(input_path.read_text(encoding="utf-8", errors="replace"))
        final = output_path.with_suffix(".html")
        final.write_text(f"<!doctype html><html><meta charset='utf-8'><body>{body}</body></html>", encoding="utf-8")
        return final, ".html", "text/html", "document.html", {}
    if tool == "html_to_md":
        soup = BeautifulSoup(input_path.read_text(encoding="utf-8", errors="replace"), "html.parser")
        lines = []
        for el in soup.find_all(["h1", "h2", "h3", "p", "li"]):
            if el.name == "h1":
                lines.append(f"# {el.get_text()}")
            elif el.name == "h2":
                lines.append(f"## {el.get_text()}")
            elif el.name == "h3":
                lines.append(f"### {el.get_text()}")
            elif el.name == "li":
                lines.append(f"- {el.get_text()}")
            else:
                lines.append(el.get_text())
        final = output_path.with_suffix(".md")
        final.write_text("\n\n".join(lines), encoding="utf-8")
        return final, ".md", "text/markdown", "document.md", {}

    raise DocumentProcessingError(f"Unsupported conversion tool: {tool}")
