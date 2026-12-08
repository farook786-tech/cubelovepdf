import base64
import io

import openpyxl
import pdfplumber
import pikepdf
from docx import Document
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from tests.conftest import csrf_headers, make_sample_pdf


def _upload(client: TestClient, name: str, data: bytes, mime: str) -> str:
    res = client.post(
        "/api/files/upload",
        headers=csrf_headers(client),
        files={"file": (name, io.BytesIO(data), mime)},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _run_job(client: TestClient, tool: str, file_ids: list[str], options: dict | None = None) -> dict:
    res = client.post(
        "/api/jobs",
        headers=csrf_headers(client),
        json={"tool": tool, "input_file_ids": file_ids, "options": options or {}},
    )
    assert res.status_code == 200, res.text
    job_id = res.json()["id"]
    st = client.get(f"/api/jobs/{job_id}")
    assert st.status_code == 200
    return st.json()


def _make_table_pdf() -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf)
    data = [
        ["Item", "Qty", "Price"],
        ["Widget A", "10", "$50"],
        ["Widget B", "4", "$20"],
    ]
    tbl = Table(data)
    tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ]
        )
    )
    doc.build([tbl])
    return buf.getvalue()


def test_page_numbers_watermark_and_crop(client: TestClient):
    pdf_bytes = make_sample_pdf(["Page One", "Page Two"])
    fid = _upload(client, "doc.pdf", pdf_bytes, "application/pdf")

    # Page numbers
    j_pn = _run_job(
        client,
        "page_numbers",
        [fid],
        {"position": "bottom-right", "format": "page_n_of_total", "start_number": 5},
    )
    assert j_pn["status"] == "done"
    dl_pn = client.get(f"/api/files/{j_pn['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl_pn.content)) as p:
        assert "Page 5 of 6" in (p.pages[0].extract_text() or "")

    # Text watermark
    j_wm = _run_job(
        client,
        "watermark",
        [fid],
        {"text": "INTERNAL", "opacity": 0.3, "angle": 45, "position": "center"},
    )
    assert j_wm["status"] == "done"

    # Crop PDF
    j_crop = _run_job(
        client,
        "crop",
        [fid],
        {"box": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8}, "pages": [1]},
    )
    assert j_crop["status"] == "done"
    dl_crop = client.get(f"/api/files/{j_crop['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_crop.content)) as p:
        mb0 = [float(v) for v in p.pages[0].MediaBox]
        mb1 = [float(v) for v in p.pages[1].MediaBox]
        assert (mb0[2] - mb0[0]) < (mb1[2] - mb1[0])


def test_pdf_to_word_and_pdf_to_excel(client: TestClient):
    tbl_pdf = _make_table_pdf()
    fid = _upload(client, "table.pdf", tbl_pdf, "application/pdf")

    j_word = _run_job(client, "pdf_to_word", [fid])
    assert j_word["status"] == "done"
    dl_word = client.get(f"/api/files/{j_word['result_file_id']}/download")
    doc = Document(io.BytesIO(dl_word.content))
    assert len(doc.tables) >= 1
    assert "Widget A" in doc.tables[0].cell(1, 0).text

    j_excel = _run_job(client, "pdf_to_excel", [fid])
    assert j_excel["status"] == "done"
    dl_excel = client.get(f"/api/files/{j_excel['result_file_id']}/download")
    wb = openpyxl.load_workbook(io.BytesIO(dl_excel.content))
    assert len(wb.sheetnames) >= 1
    ws = wb[wb.sheetnames[0]]
    assert ws.cell(2, 1).value == "Widget A"
    wb.close()


def test_edit_pdf_annotations(client: TestClient):
    pdf_bytes = make_sample_pdf(["Base page"])
    fid = _upload(client, "base.pdf", pdf_bytes, "application/pdf")

    img = Image.new("RGB", (40, 40), (20, 180, 90))
    ibuf = io.BytesIO()
    img.save(ibuf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(ibuf.getvalue()).decode("ascii")

    items = [
        {"type": "text", "page": 1, "x": 0.2, "y": 0.2, "text": "SIGNED_OK", "fontSize": 16, "color": "#111827"},
        {"type": "rect", "page": 1, "x": 0.1, "y": 0.3, "width": 0.3, "height": 0.1, "color": "#dc2626"},
        {"type": "circle", "page": 1, "x": 0.5, "y": 0.3, "width": 0.15, "height": 0.15, "color": "#2563eb"},
        {"type": "highlight", "page": 1, "x": 0.1, "y": 0.5, "width": 0.4, "height": 0.05, "color": "#facc15"},
        {"type": "draw", "page": 1, "points": [[0.1, 0.7], [0.3, 0.75], [0.5, 0.7]], "color": "#000000"},
        {"type": "image", "page": 1, "x": 0.6, "y": 0.6, "width": 0.2, "height": 0.2, "dataUrl": data_url},
    ]

    j_edit = _run_job(client, "edit", [fid], {"items": items})
    assert j_edit["status"] == "done"
    dl_edit = client.get(f"/api/files/{j_edit['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl_edit.content)) as p:
        assert "SIGNED_OK" in (p.pages[0].extract_text() or "")


def test_redact_pdf_permanently_removes_text_and_metadata(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 16)
    c.drawString(72, 720, "PUBLIC_HEADER_VISIBLE")
    c.drawString(72, 650, "TOP_SECRET_SSN_12345")
    c.showPage()
    c.save()

    # Inject metadata, annotation, attachment, and bookmark containing secret text
    enriched = io.BytesIO()
    with pikepdf.open(io.BytesIO(buf.getvalue())) as src:
        src.docinfo["/Title"] = "TOP_SECRET_META"
        src.docinfo["/Subject"] = "TOP_SECRET_META_SUBJECT"
        annot = src.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name("/Annot"),
                Subtype=pikepdf.Name("/Text"),
                Rect=[50, 50, 80, 80],
                Contents="TOP_SECRET_ANNOT",
            )
        )
        src.pages[0]["/Annots"] = pikepdf.Array([annot])
        src.attachments["secret.txt"] = b"TOP_SECRET_ATTACH"
        with src.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("TOP_SECRET_BOOKMARK", 0))
        src.save(enriched)

    fid = _upload(client, "sensitive.pdf", enriched.getvalue(), "application/pdf")
    j_red = _run_job(
        client,
        "redact",
        [fid],
        {"boxes": [{"page": 1, "x": 0.05, "y": 0.15, "width": 0.85, "height": 0.15}]},
    )
    assert j_red["status"] == "done"
    dl_red = client.get(f"/api/files/{j_red['result_file_id']}/download")
    assert dl_red.status_code == 200

    # Verify zero recoverable text on rasterized page
    with pdfplumber.open(io.BytesIO(dl_red.content)) as p:
        extracted = p.pages[0].extract_text() or ""
        assert "TOP_SECRET_SSN_12345" not in extracted
        assert extracted.strip() == ""

    # Verify metadata, annotations, attachments, and bookmarks are stripped
    with pikepdf.open(io.BytesIO(dl_red.content)) as out_pdf:
        assert len(out_pdf.docinfo) == 0
        assert len(out_pdf.attachments) == 0
        assert "/Annots" not in out_pdf.pages[0]
        assert "/Outlines" not in out_pdf.Root
        raw_bytes = dl_red.content
        for secret_str in (
            b"TOP_SECRET_META",
            b"TOP_SECRET_ANNOT",
            b"TOP_SECRET_ATTACH",
            b"TOP_SECRET_BOOKMARK",
        ):
            assert secret_str not in raw_bytes
