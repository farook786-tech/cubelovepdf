import io

import pdfplumber
import pikepdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from tests.conftest import csrf_headers


def _upload_pdf(client: TestClient, name: str, data: bytes) -> str:
    res = client.post(
        "/api/files/upload",
        headers=csrf_headers(client),
        files={"file": (name, io.BytesIO(data), "application/pdf")},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _inspect(client: TestClient, fid: str) -> dict:
    res = client.get(f"/api/files/{fid}/text-blocks")
    assert res.status_code == 200, res.text
    return res.json()


def _run_edit_text(client: TestClient, fid: str, edits: list[dict], confirm_sig: bool = False) -> dict:
    res = client.post(
        "/api/jobs",
        headers=csrf_headers(client),
        json={
            "tool": "edit_text",
            "input_file_ids": [fid],
            "options": {"edits": edits, "confirm_break_signature": confirm_sig},
        },
    )
    assert res.status_code == 200, res.text
    job_id = res.json()["id"]
    st = client.get(f"/api/jobs/{job_id}")
    assert st.status_code == 200
    return st.json()


def test_edit_text_preserves_images_links_bookmarks_and_removes_old_text(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 14)
    c.drawString(72, 740, "KEEP_ME_HEADER")
    c.drawString(72, 700, "OLD_REPLACE_TARGET")
    img = Image.new("RGB", (30, 30), (200, 40, 40))
    c.drawImage(ImageReader(img), 72, 600, width=30, height=30)
    c.linkURL("https://example.internal", (72, 560, 200, 580))
    c.bookmarkPage("sec1")
    c.addOutlineEntry("Section 1", "sec1")
    c.showPage()
    c.save()

    fid = _upload_pdf(client, "pres.pdf", buf.getvalue())
    info = _inspect(client, fid)
    blk = next(b for b in info["pages"][0]["blocks"] if "OLD_REPLACE_TARGET" in b["text"])

    job = _run_edit_text(
        client,
        fid,
        [
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": "NEW_UPDATED_TEXT",
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": blk["size"],
                "color": "#2563eb",
                "bold": False,
                "italic": False,
            }
        ],
    )
    assert job["status"] == "done", job["message"]
    dl = client.get(f"/api/files/{job['result_file_id']}/download")

    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "OLD_REPLACE_TARGET" not in txt
        assert "NEW_UPDATED_TEXT" in txt
        assert "KEEP_ME_HEADER" in txt
        assert len(p.pages[0].images) >= 1

    with pikepdf.open(io.BytesIO(dl.content)) as out_pdf:
        assert len(out_pdf.pages[0].get("/Annots", [])) >= 1
        assert "/Outlines" in out_pdf.Root


def test_edit_text_tamil_conjuncts_and_english_harfbuzz_subset(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 14)
    c.drawString(72, 720, "REPLACE_WITH_TAMIL")
    c.showPage()
    c.save()

    fid = _upload_pdf(client, "tamil_target.pdf", buf.getvalue())
    info = _inspect(client, fid)
    blk = info["pages"][0]["blocks"][0]

    tamil_mixed = "தமிழ் ஸ்ரீ க்ஷ English"
    job = _run_edit_text(
        client,
        fid,
        [
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": tamil_mixed,
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": 14,
                "color": "#111827",
                "bold": False,
                "italic": False,
            }
        ],
    )
    assert job["status"] == "done", job["message"]
    assert "NotoSansTamil-Regular.ttf" in job["result_meta"]["fallback_fonts"]

    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        extracted = p.pages[0].extract_text() or ""
        assert "REPLACE_WITH_TAMIL" not in extracted
        assert "தமிழ்" in extracted
        assert "English" in extracted


def test_edit_text_table_and_multicolumn(client: TestClient):
    # Table PDF
    tbuf = io.BytesIO()
    doc = SimpleDocTemplate(tbuf)
    tbl = Table([["Item", "Amount"], ["Alpha", "100"], ["Beta", "200"]])
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
    doc.build([tbl])
    f_tbl = _upload_pdf(client, "table.pdf", tbuf.getvalue())
    info_tbl = _inspect(client, f_tbl)
    alpha_blk = next(b for b in info_tbl["pages"][0]["blocks"] if "Alpha" in b["text"])
    j_tbl = _run_edit_text(
        client,
        f_tbl,
        [
            {
                "page": 1,
                "old_text": alpha_blk["text"],
                "new_text": "Gamma 999",
                "orig_x": alpha_blk["x"],
                "orig_y": alpha_blk["y"],
                "orig_width": alpha_blk["width"],
                "orig_height": alpha_blk["height"],
                "new_x": alpha_blk["x"],
                "new_y": alpha_blk["y"],
                "size": alpha_blk["size"],
                "color": "#111827",
                "bold": False,
                "italic": False,
            }
        ],
    )
    assert j_tbl["status"] == "done"
    dl_tbl = client.get(f"/api/files/{j_tbl['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl_tbl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "Alpha" not in txt
        assert "Gamma" in txt

    # Multi-column PDF
    mbuf = io.BytesIO()
    mc = canvas.Canvas(mbuf)
    mc.setFont("Helvetica", 12)
    mc.drawString(50, 700, "LEFT_COL_OLD")
    mc.drawString(350, 700, "RIGHT_COL_KEEP")
    mc.showPage()
    mc.save()
    f_col = _upload_pdf(client, "cols.pdf", mbuf.getvalue())
    info_col = _inspect(client, f_col)
    left_blk = next(b for b in info_col["pages"][0]["blocks"] if "LEFT_COL_OLD" in b["text"])
    j_col = _run_edit_text(
        client,
        f_col,
        [
            {
                "page": 1,
                "old_text": left_blk["text"],
                "new_text": "LEFT_COL_NEW",
                "orig_x": left_blk["x"],
                "orig_y": left_blk["y"],
                "orig_width": left_blk["width"],
                "orig_height": left_blk["height"],
                "new_x": left_blk["x"],
                "new_y": left_blk["y"],
                "size": 12,
                "color": "#111827",
                "bold": False,
                "italic": False,
            }
        ],
    )
    assert j_col["status"] == "done"
    dl_col = client.get(f"/api/files/{j_col['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl_col.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "LEFT_COL_OLD" not in txt
        assert "LEFT_COL_NEW" in txt
        assert "RIGHT_COL_KEEP" in txt


def test_edit_text_invoice_bold_fallback_and_hidden_copies_cleaned(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(72, 720, "INV_OLD_999")
    c.showPage()
    c.save()

    enriched = io.BytesIO()
    with pikepdf.open(io.BytesIO(buf.getvalue())) as pdf:
        pdf.docinfo["/Title"] = "Invoice INV_OLD_999"
        with pdf.open_metadata() as meta:
            meta["dc:title"] = "INV_OLD_999"
        with pdf.open_outline() as out:
            out.root.append(pikepdf.OutlineItem("INV_OLD_999", 0))
        pdf.save(enriched)

    fid = _upload_pdf(client, "invoice.pdf", enriched.getvalue())
    info = _inspect(client, fid)
    blk = info["pages"][0]["blocks"][0]
    assert blk["bold"] is True

    job = _run_edit_text(
        client,
        fid,
        [
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": "INV_NEW_1000",
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": 14,
                "color": "#111827",
                "bold": True,
                "italic": False,
            }
        ],
    )
    assert job["status"] == "done"
    assert "NotoSans-Bold.ttf" in job["result_meta"]["fallback_fonts"]
    assert "docinfo" in job["result_meta"]["hidden_copies_cleaned"]
    assert "xmp_metadata" in job["result_meta"]["hidden_copies_cleaned"]
    assert "bookmarks" in job["result_meta"]["hidden_copies_cleaned"]

    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    assert b"INV_OLD_999" not in dl.content


def test_edit_text_form_xobject_split_tj_and_spacing(client: TestClient):
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    font_dict = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type1"),
            BaseFont=pikepdf.Name("/Helvetica"),
        )
    )
    form_xobj = pdf.make_stream(b"BT /F1 14 Tf 1 0 0 1 72 680 Tm (FORM_OLD_TEXT) Tj ET")
    form_xobj["/Type"] = pikepdf.Name("/XObject")
    form_xobj["/Subtype"] = pikepdf.Name("/Form")
    form_xobj["/BBox"] = pikepdf.Array([0, 0, 595, 842])
    form_xobj["/Resources"] = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font_dict))

    page["/Resources"] = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(F1=font_dict),
        XObject=pikepdf.Dictionary(FM1=form_xobj),
    )
    page.Contents = pdf.make_stream(
        b"BT /F1 14 Tf 1 Tc 2 Tw 100 Tz 1 0 0 1 72 740 Tm [(SPLIT_) -50 (OLD)] TJ ET\n"
        b"q 1 0 0 1 0 0 cm /FM1 Do Q"
    )
    buf = io.BytesIO()
    pdf.save(buf)

    fid = _upload_pdf(client, "xobj_tj.pdf", buf.getvalue())
    info = _inspect(client, fid)
    edits = []
    for blk in info["pages"][0]["blocks"]:
        edits.append(
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": "REPLACED_OK",
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": 14,
                "color": "#111827",
                "bold": False,
                "italic": False,
            }
        )
    job = _run_edit_text(client, fid, edits)
    assert job["status"] == "done"
    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "FORM_OLD_TEXT" not in txt
        assert "SPLIT_OLD" not in txt
        assert "REPLACED_OK" in txt


def test_edit_text_unmapped_type0_signed_scanned_encrypted_and_damaged(client: TestClient):
    # 1. Signed PDF blocked by default, allowed with explicit confirmation
    sbuf = io.BytesIO()
    sc = canvas.Canvas(sbuf)
    sc.drawString(72, 720, "SIGNED_DOC_TEXT")
    sc.showPage()
    sc.save()
    sig_stream = io.BytesIO()
    with pikepdf.open(io.BytesIO(sbuf.getvalue())) as spdf:
        sig_field = spdf.make_indirect(pikepdf.Dictionary(FT=pikepdf.Name("/Sig"), T="Sig1"))
        spdf.Root["/AcroForm"] = pikepdf.Dictionary(SigFlags=3, Fields=pikepdf.Array([sig_field]))
        spdf.save(sig_stream)
    f_sig = _upload_pdf(client, "signed.pdf", sig_stream.getvalue())
    info_sig = _inspect(client, f_sig)
    assert info_sig["has_signature"] is True
    blk_s = info_sig["pages"][0]["blocks"][0]
    edit_payload = [
        {
            "page": 1,
            "old_text": blk_s["text"],
            "new_text": "UNSIGNED_NOW",
            "orig_x": blk_s["x"],
            "orig_y": blk_s["y"],
            "orig_width": blk_s["width"],
            "orig_height": blk_s["height"],
            "new_x": blk_s["x"],
            "new_y": blk_s["y"],
            "size": 12,
            "color": "#111827",
            "bold": False,
            "italic": False,
        }
    ]
    j_blocked = _run_edit_text(client, f_sig, edit_payload, confirm_sig=False)
    assert j_blocked["status"] == "failed"
    assert "signature" in j_blocked["message"].lower()

    j_ok = _run_edit_text(client, f_sig, edit_payload, confirm_sig=True)
    assert j_ok["status"] == "done"

    # 2. Scanned PDF detection
    sc_buf = io.BytesIO()
    sc_can = canvas.Canvas(sc_buf)
    sc_can.drawImage(ImageReader(Image.new("RGB", (200, 200), (220, 220, 220))), 50, 500)
    sc_can.showPage()
    sc_can.save()
    f_scan = _upload_pdf(client, "scan.pdf", sc_buf.getvalue())
    info_scan = _inspect(client, f_scan)
    assert info_scan["pages"][0]["is_scanned"] is True

    # 3. Encrypted PDF
    ebuf = io.BytesIO()
    with pikepdf.open(io.BytesIO(sbuf.getvalue())) as epdf:
        epdf.save(ebuf, encryption=pikepdf.Encryption(owner="pw", user="pw", R=6))
    f_enc = _upload_pdf(client, "enc.pdf", ebuf.getvalue())
    res_enc = client.get(f"/api/files/{f_enc}/text-blocks")
    assert res_enc.status_code == 400
    assert "password" in res_enc.json()["detail"].lower()

    # 4. Damaged PDF
    f_bad = _upload_pdf(client, "bad.pdf", b"%PDF-1.4\nbroken content")
    res_bad = client.get(f"/api/files/{f_bad}/text-blocks")
    assert res_bad.status_code == 400

    # 5. Type0/CID font lacking ToUnicode -> marked not editable
    t0_pdf = pikepdf.Pdf.new()
    p0 = t0_pdf.add_blank_page(page_size=(595, 842))
    cid_desc = t0_pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/CIDFontType2"),
            BaseFont=pikepdf.Name("/CustomCID"),
        )
    )
    t0_font = t0_pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type0"),
            BaseFont=pikepdf.Name("/CustomCID"),
            Encoding=pikepdf.Name("/Identity-H"),
            DescendantFonts=pikepdf.Array([cid_desc]),
        )
    )
    p0["/Resources"] = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=t0_font))
    p0.Contents = t0_pdf.make_stream(b"BT /F1 12 Tf 1 0 0 1 72 720 Tm <00410042> Tj ET")
    t0_buf = io.BytesIO()
    t0_pdf.save(t0_buf)
    f_t0 = _upload_pdf(client, "unmapped_cid.pdf", t0_buf.getvalue())
    info_t0 = _inspect(client, f_t0)
    if info_t0["pages"][0]["blocks"]:
        assert info_t0["pages"][0]["blocks"][0]["editable"] is False
        assert info_t0["pages"][0]["blocks"][0]["reason"] != ""


def test_edit_text_identifies_and_matches_embedded_truetype_font(client: TestClient):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from app.config import settings

    ttf_path = settings.FONTS_DIR / "NotoSans-Italic.ttf"
    pdfmetrics.registerFont(TTFont("CustomEmbeddedItalic", str(ttf_path)))

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("CustomEmbeddedItalic", 14)
    c.drawString(72, 720, "EMBEDDED_FONT_OLD")
    c.showPage()
    c.save()

    fid = _upload_pdf(client, "embedded_ttf.pdf", buf.getvalue())
    info = _inspect(client, fid)
    blk = info["pages"][0]["blocks"][0]
    assert "NotoSans-Italic" in blk["fontname"]

    job = _run_edit_text(
        client,
        fid,
        [
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": "OLD_FONT_EMBED",
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": blk["size"],
                "color": "#111827",
                "fontname": blk["fontname"],
                "bold": blk["bold"],
                "italic": blk["italic"],
            }
        ],
    )
    assert job["status"] == "done", job["message"]
    assert any("NotoSans-Italic" in f for f in job["result_meta"]["matched_fonts"])
    assert job["result_meta"]["fallback_fonts"] == []

    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "EMBEDDED_FONT_OLD" not in txt
        assert "OLD_FONT_EMBED" in txt


def test_edit_text_multiline_wrap_and_add_new_content(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 12)
    c.drawString(72, 720, "ORIGINAL_LINE_TEXT")
    c.showPage()
    c.save()
    fid = _upload_pdf(client, "multiline.pdf", buf.getvalue())
    info = _inspect(client, fid)
    blk = info["pages"][0]["blocks"][0]

    long_wrapped = (
        "LINE_ONE_EXPLICIT\n"
        "This is a much longer second paragraph line that should automatically wrap cleanly inside the page width without overflowing."
    )
    job = _run_edit_text(
        client,
        fid,
        [
            {
                "page": 1,
                "old_text": blk["text"],
                "new_text": long_wrapped,
                "orig_x": blk["x"],
                "orig_y": blk["y"],
                "orig_width": blk["width"],
                "orig_height": blk["height"],
                "new_x": blk["x"],
                "new_y": blk["y"],
                "size": 12,
                "color": "#111827",
                "fontname": blk["fontname"],
                "bold": False,
                "italic": False,
            },
            {
                "page": 1,
                "old_text": "",
                "new_text": "ADDED_NEW_BLOCK_LINE1\nADDED_NEW_BLOCK_LINE2",
                "orig_x": 0.1,
                "orig_y": 0.4,
                "orig_width": 0.4,
                "orig_height": 0.03,
                "new_x": 0.1,
                "new_y": 0.4,
                "size": 12,
                "color": "#2563EB",
                "fontname": "NotoSans-Regular",
                "bold": False,
                "italic": False,
            },
        ],
    )
    assert job["status"] == "done", job["message"]
    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "ORIGINAL_LINE_TEXT" not in txt
        assert "LINE_ONE_EXPLICIT" in txt
        assert "overflowing." in txt
        assert "ADDED_NEW_BLOCK_LINE1" in txt
        assert "ADDED_NEW_BLOCK_LINE2" in txt
        words = p.pages[0].extract_words()
        # Verify LINE_ONE_EXPLICIT and overflowing. are on different Y coordinates (wrapped onto multiple lines)
        y1 = next(w["top"] for w in words if "LINE_ONE_EXPLICIT" in w["text"])
        y2 = next(w["top"] for w in words if "overflowing." in w["text"])
        assert y2 > y1 + 10


def test_unified_edit_combines_text_edits_scanned_ocr_patch_and_annotations(client: TestClient):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 12)
    c.drawString(72, 720, "UNIFIED_OLD_TEXT")
    c.showPage()
    c.save()
    fid = _upload_pdf(client, "unified.pdf", buf.getvalue())
    info = _inspect(client, fid)
    blk = info["pages"][0]["blocks"][0]

    headers = csrf_headers(client)
    res = client.post(
        "/api/jobs",
        json={
            "tool": "edit",
            "input_file_ids": [fid],
            "options": {
                "edits": [
                    {
                        "page": 1,
                        "old_text": blk["text"],
                        "new_text": "UNIFIED_NEW_TEXT",
                        "orig_x": blk["x"],
                        "orig_y": blk["y"],
                        "orig_width": blk["width"],
                        "orig_height": blk["height"],
                        "new_x": blk["x"],
                        "new_y": blk["y"],
                        "size": 12,
                        "color": "#111827",
                        "fontname": blk["fontname"],
                        "bold": False,
                        "italic": False,
                    },
                    {
                        "page": 1,
                        "old_text": "SCANNED_OCR_OLD",
                        "new_text": "SCANNED_OCR_REPLACED",
                        "orig_x": 0.1,
                        "orig_y": 0.3,
                        "orig_width": 0.3,
                        "orig_height": 0.03,
                        "new_x": 0.1,
                        "new_y": 0.3,
                        "size": 12,
                        "color": "#111827",
                        "fontname": "OCR-Matched (NotoSans)",
                        "bold": False,
                        "italic": False,
                        "is_scanned_ocr": True,
                    },
                ],
                "items": [
                    {"page": 1, "type": "erase", "x": 0.1, "y": 0.5, "width": 0.2, "height": 0.05, "color": "#ffffff"},
                    {"page": 1, "type": "text", "text": "PATCHED_LABEL", "x": 0.1, "y": 0.5, "fontSize": 12, "color": "#2563eb"},
                ],
            },
        },
        headers=headers,
    )
    assert res.status_code == 200, res.text
    job = client.get(f"/api/jobs/{res.json()['id']}").json()
    assert job["status"] == "done", job["message"]
    assert job["result_meta"]["items_applied"] == 2

    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "UNIFIED_OLD_TEXT" not in txt
        assert "UNIFIED_NEW_TEXT" in txt
        assert "SCANNED_OCR_REPLACED" in txt
        assert "PATCHED_LABEL" in txt


def test_scanned_pdf_foxit_style_ocr_detection_and_edit(client: TestClient):
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.utils import ImageReader
    from app.config import settings
    from app.workers.engines.ocr import find_tesseract

    if not find_tesseract():
        pytest.skip("Tesseract not installed")

    # Render a scanned image-only PDF with blue heading and a 2-column line
    img = Image.new("RGB", (1200, 900), (246, 246, 244))
    draw = ImageDraw.Draw(img)
    font_bold = ImageFont.truetype(str(settings.FONTS_DIR / "NotoSans-Bold.ttf"), 38)
    font_reg = ImageFont.truetype(str(settings.FONTS_DIR / "NotoSans-Regular.ttf"), 28)
    draw.text((80, 90), "TECHNICAL REPORT", fill=(25, 80, 200), font=font_bold)
    draw.text((80, 220), "Project Name", fill=(20, 20, 20), font=font_reg)
    draw.text((520, 220), "Hospital Building", fill=(20, 20, 20), font=font_reg)

    ibuf = io.BytesIO()
    img.save(ibuf, format="PNG")
    ibuf.seek(0)

    pbuf = io.BytesIO()
    c = canvas.Canvas(pbuf, pagesize=(600, 450))
    c.drawImage(ImageReader(ibuf), 0, 0, width=600, height=450)
    c.showPage()
    c.save()

    fid = _upload_pdf(client, "scanned_scan.pdf", pbuf.getvalue())
    info = _inspect(client, fid)
    assert info["ocr_available"] is True
    assert info["pages"][0]["is_scanned"] is True
    blocks = info["pages"][0]["blocks"]
    assert len(blocks) >= 3
    assert all(b["is_scanned_ocr"] is True and b["editable"] is True for b in blocks)

    # Column splitting: "Project Name" and "Hospital Building" should be separate blocks
    hosp_blk = next(b for b in blocks if "Hospital" in b["text"])
    assert "Project" not in hosp_blk["text"]

    # Blue heading color should be detected as bluish (B > R)
    head_blk = next(b for b in blocks if "TECHNICAL" in b["text"])
    r_h = int(head_blk["color"][1:3], 16)
    b_h = int(head_blk["color"][5:7], 16)
    assert b_h > r_h + 40

    headers = csrf_headers(client)
    res = client.post(
        "/api/jobs",
        json={
            "tool": "edit",
            "input_file_ids": [fid],
            "options": {
                "edits": [
                    {
                        "page": 1,
                        "old_text": hosp_blk["text"],
                        "new_text": "District Medical Center",
                        "orig_x": hosp_blk["x"],
                        "orig_y": hosp_blk["y"],
                        "orig_width": hosp_blk["width"],
                        "orig_height": hosp_blk["height"],
                        "new_x": hosp_blk["x"],
                        "new_y": hosp_blk["y"],
                        "size": hosp_blk["size"],
                        "color": hosp_blk["color"],
                        "fontname": hosp_blk["fontname"],
                        "bold": hosp_blk["bold"],
                        "italic": False,
                        "is_scanned_ocr": True,
                    }
                ],
                "items": [],
            },
        },
        headers=headers,
    )
    assert res.status_code == 200, res.text
    job = client.get(f"/api/jobs/{res.json()['id']}").json()
    assert job["status"] == "done", job["message"]
    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    with pdfplumber.open(io.BytesIO(dl.content)) as p:
        txt = p.pages[0].extract_text() or ""
        assert "District Medical Center" in txt


def _scan_pdf(text: str, font_name: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.utils import ImageReader
    from app.config import settings

    img = Image.new("RGB", (1200, 900), "white")
    font = ImageFont.truetype(str(settings.FONTS_DIR / font_name), 48)
    ImageDraw.Draw(img).text((100, 120), text, fill="black", font=font)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 450))
    c.drawImage(ImageReader(img), 0, 0, width=600, height=450)
    c.save()
    return buf.getvalue()


def test_replace_area_text_is_visible_above_patch(client: TestClient):
    import numpy as np
    import pypdfium2 as pdfium

    fid = _upload_pdf(client, "replace.pdf", _scan_pdf("OLD SCANNED LINE", "NotoSans-Regular.ttf"))
    box = {"x": 0.05, "y": 0.1, "width": 0.8, "height": 0.12}
    edit = {
        "page": 1, "old_text": "", "new_text": "NEW", "size": 24, "color": "#ff0000", "fontname": "NotoSans-Regular",
        "orig_x": box["x"], "orig_y": box["y"], "orig_width": box["width"], "orig_height": box["height"],
        "new_x": box["x"], "new_y": box["y"], "bold": False, "italic": False,
    }
    items = [
        {"page": 1, "type": "erase", **box, "color": "auto"},
        {"page": 1, "type": "rect", "x": 0.1, "y": 0.6, "width": 0.3, "height": 0.2, "color": "#0000ff"},
    ]
    res = client.post(
        "/api/jobs",
        json={"tool": "edit", "input_file_ids": [fid], "options": {"edits": [edit], "items": items}},
        headers=csrf_headers(client),
    )
    job = client.get(f"/api/jobs/{res.json()['id']}").json()
    assert job["status"] == "done", job["message"]
    assert job["result_meta"]["items_applied"] == 2
    dl = client.get(f"/api/files/{job['result_file_id']}/download")
    rgb = np.asarray(pdfium.PdfDocument(dl.content)[0].render(scale=2).to_pil().convert("RGB")).astype(int)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    assert ((r > 200) & (g < 80) & (b < 80)).sum() > 100, "new text is hidden"
    assert ((b > 200) & (r < 80) & (g < 80)).sum() > 100, "rectangle is missing"
    assert (rgb.max(axis=2) < 80).sum() == 0, "old scanned text is still visible"


def test_scanned_tamil_text_is_detected(client: TestClient):
    import pytesseract
    from app.workers.engines.ocr import find_tesseract, tessdata_config

    if not find_tesseract():
        pytest.skip("Tesseract not installed")
    pytesseract.pytesseract.tesseract_cmd = find_tesseract()
    tessdata_config()
    if "tam" not in pytesseract.get_languages():
        pytest.skip("Tamil language data not installed")
    fid = _upload_pdf(client, "tamil.pdf", _scan_pdf("தமிழ் வணக்கம்", "NotoSansTamil-Regular.ttf"))
    text = " ".join(b["text"] for b in _inspect(client, fid)["pages"][0]["blocks"])
    assert any("஀" <= ch <= "௿" for ch in text), text
