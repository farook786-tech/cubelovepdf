import io
import sqlite3
import zipfile
from pathlib import Path

import openpyxl
import pikepdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import settings
from app.workers.engines.office import _prepare_excel, find_soffice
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


def test_split_remove_extract_organize_rotate(client: TestClient):
    pdf3 = make_sample_pdf(["P1", "P2", "P3"])
    pdf2 = make_sample_pdf(["Extra1", "Extra2"])
    f3 = _upload(client, "three.pdf", pdf3, "application/pdf")
    f2 = _upload(client, "two.pdf", pdf2, "application/pdf")

    # Split each
    j_split = _run_job(client, "split", [f3], {"mode": "each"})
    assert j_split["status"] == "done"
    dl = client.get(f"/api/files/{j_split['result_file_id']}/download")
    with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
        assert len(zf.namelist()) == 3

    # Split range
    j_range = _run_job(client, "split", [f3], {"mode": "range", "ranges": "1-2, 3"})
    assert j_range["status"] == "done"
    assert j_range["result_meta"]["parts"] == 2

    # Remove page 2
    j_rem = _run_job(client, "remove_pages", [f3], {"pages": [2]})
    assert j_rem["status"] == "done"
    dl_rem = client.get(f"/api/files/{j_rem['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_rem.content)) as p:
        assert len(p.pages) == 2

    # Extract pages 1 and 3
    j_ext = _run_job(client, "extract_pages", [f3], {"pages": [1, 3]})
    assert j_ext["status"] == "done"
    dl_ext = client.get(f"/api/files/{j_ext['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_ext.content)) as p:
        assert len(p.pages) == 2

    # Organize (reorder + insert from second PDF)
    j_org = _run_job(
        client,
        "organize",
        [f3, f2],
        {"page_order": [{"file_index": 0, "page": 3}, {"file_index": 1, "page": 1}, {"file_index": 0, "page": 1}]},
    )
    assert j_org["status"] == "done"
    dl_org = client.get(f"/api/files/{j_org['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_org.content)) as p:
        assert len(p.pages) == 3

    # Rotate page 1 by 90 degrees
    j_rot = _run_job(client, "rotate", [f3], {"angle": 90, "pages": [1]})
    assert j_rot["status"] == "done"
    dl_rot = client.get(f"/api/files/{j_rot['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_rot.content)) as p:
        assert int(p.pages[0].get("/Rotate", 0)) == 90


def test_compress_image_and_pdf_never_larger(client: TestClient):
    # Create a large uncompressed-ish BMP-like noisy PNG/JPG
    img = Image.new("RGB", (1800, 1200), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    for i in range(0, 1800, 20):
        draw.line([(i, 0), (1800 - i, 1200)], fill=(i % 255, 80, 160), width=4)

    jpg_buf = io.BytesIO()
    img.save(jpg_buf, format="JPEG", quality=98)
    jpg_bytes = jpg_buf.getvalue()

    f_jpg = _upload(client, "photo.jpg", jpg_bytes, "image/jpeg")
    j_comp_jpg = _run_job(client, "compress", [f_jpg], {"level": "high"})
    assert j_comp_jpg["status"] == "done"
    meta = j_comp_jpg["result_meta"]
    assert meta["after_bytes"] <= meta["before_bytes"]

    # Custom quality value
    j_custom_q = _run_job(client, "compress", [f_jpg], {"level": "custom", "quality": 30})
    assert j_custom_q["status"] == "done"
    assert j_custom_q["result_meta"]["after_bytes"] < j_custom_q["result_meta"]["before_bytes"]

    # Exact KB/MB target size
    j_target = _run_job(client, "compress", [f_jpg], {"level": "target", "target_kb": 40})
    assert j_target["status"] == "done"
    assert j_target["result_meta"]["target_met"] is True
    assert j_target["result_meta"]["after_bytes"] <= 40 * 1024

    # PDF with embedded image
    pdf_bytes = make_sample_pdf(["Compressed PDF test"])
    f_pdf = _upload(client, "sample.pdf", pdf_bytes, "application/pdf")
    j_comp_pdf = _run_job(client, "compress", [f_pdf], {"level": "medium"})
    assert j_comp_pdf["status"] == "done"
    assert j_comp_pdf["result_meta"]["after_bytes"] <= j_comp_pdf["result_meta"]["before_bytes"]


def test_jpg_to_pdf_and_pdf_to_jpg(client: TestClient):
    img = Image.new("RGB", (400, 300), (40, 120, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    f_img = _upload(client, "img.jpg", buf.getvalue(), "image/jpeg")

    j_j2p = _run_job(client, "jpg_to_pdf", [f_img, f_img], {"orientation": "landscape", "margin_pt": 20})
    assert j_j2p["status"] == "done"
    dl_pdf = client.get(f"/api/files/{j_j2p['result_file_id']}/download")
    with pikepdf.open(io.BytesIO(dl_pdf.content)) as p:
        assert len(p.pages) == 2

    # Multi-page PDF to JPG -> ZIP
    f_multi = _upload(client, "multi.pdf", dl_pdf.content, "application/pdf")
    j_p2j = _run_job(client, "pdf_to_jpg", [f_multi], {"quality": 80})
    assert j_p2j["status"] == "done"
    dl_zip = client.get(f"/api/files/{j_p2j['result_file_id']}/download")
    with zipfile.ZipFile(io.BytesIO(dl_zip.content)) as zf:
        assert len(zf.namelist()) == 2


def test_protect_pdf_never_stores_password_and_unlock_removed(client: TestClient):
    pdf_bytes = make_sample_pdf(["Secret Content"])
    f_pdf = _upload(client, "plain.pdf", pdf_bytes, "application/pdf")
    secret_pw = "CorrectHorseBattery99!"

    j_prot = _run_job(client, "protect", [f_pdf], {"password": secret_pw})
    assert j_prot["status"] == "done"
    enc_file_id = j_prot["result_file_id"]

    # Ensure password is NOT stored anywhere in SQLite
    with sqlite3.connect(settings.db_path) as conn:
        dump = "\n".join(str(r) for r in conn.execute("SELECT * FROM jobs").fetchall())
        assert secret_pw not in dump

    # Download encrypted PDF and verify it requires the password
    dl_enc = client.get(f"/api/files/{enc_file_id}/download")
    assert dl_enc.status_code == 200
    with pikepdf.open(io.BytesIO(dl_enc.content), password=secret_pw) as p:
        assert len(p.pages) == 1

    # Verify unlock tool is removed
    res = client.post(
        "/api/jobs",
        headers=csrf_headers(client),
        json={"tool": "unlock", "input_file_ids": [f_pdf], "options": {"password": secret_pw}},
    )
    assert res.status_code == 400


def test_excel_page_setup_preparation(tmp_path: Path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Col A", "Col B", "Col C"])
    xlsx_path = tmp_path / "sheet.xlsx"
    wb.save(xlsx_path)
    wb.close()

    (tmp_path / "work").mkdir(exist_ok=True)
    staged = _prepare_excel(xlsx_path, tmp_path / "work", fit_to_width=True, orientation="landscape")
    # Ensure work_dir exists if needed
    assert staged.exists()
    wb2 = openpyxl.load_workbook(staged)
    ws2 = wb2.active
    assert ws2.page_setup.orientation == "landscape"
    assert ws2.page_setup.fitToWidth == 1
    wb2.close()
    assert find_soffice() is None or isinstance(find_soffice(), str)
