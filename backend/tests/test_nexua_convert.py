import io
import json
import shutil
import tarfile
import zipfile

import docx
import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation

from app.workers.engines.nexua_convert import run_nexua_conversion
from tests.conftest import csrf_headers, make_sample_pdf


def _upload(client: TestClient, name: str, data: bytes, mime: str) -> str:
    res = client.post(
        "/api/files/upload",
        headers=csrf_headers(client),
        files={"file": (name, io.BytesIO(data), mime)},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _run(client: TestClient, tool: str, fid: str, options: dict | None = None) -> dict:
    res = client.post(
        "/api/jobs",
        headers=csrf_headers(client),
        json={"tool": tool, "input_file_ids": [fid], "options": options or {}},
    )
    assert res.status_code == 200, res.text
    st = client.get(f"/api/jobs/{res.json()['id']}")
    assert st.status_code == 200
    assert st.json()["status"] == "done", st.json()["message"]
    return st.json()


def test_nexua_image_and_pdf_conversions(client: TestClient):
    img = Image.new("RGBA", (40, 30), (20, 120, 220, 180))
    pbuf = io.BytesIO()
    img.save(pbuf, format="PNG")
    f_png = _upload(client, "pic.png", pbuf.getvalue(), "image/png")

    for tool in ("png_to_jpg", "png_to_webp", "png_to_ico"):
        j = _run(client, tool, f_png)
        assert j["result_file_id"]

    j_res = _run(client, "resize_image", f_png, {"width": 80, "height": 60})
    dl_res = client.get(f"/api/files/{j_res['result_file_id']}/download")
    with Image.open(io.BytesIO(dl_res.content)) as out_im:
        assert out_im.size == (80, 60)

    pdf_bytes = make_sample_pdf(["Hello CubeNexua"])
    f_pdf = _upload(client, "doc.pdf", pdf_bytes, "application/pdf")
    for tool in ("pdf_to_png", "pdf_to_txt", "pdf_to_markdown", "pdf_to_html"):
        j = _run(client, tool, f_pdf)
        assert j["result_file_id"]

    j_pptx = _run(client, "pdf_to_pptx", f_pdf)
    dl_pptx = client.get(f"/api/files/{j_pptx['result_file_id']}/download")
    prs = Presentation(io.BytesIO(dl_pptx.content))
    assert len(prs.slides) == 1
    # Text stays editable (text boxes, not a picture of the page)
    assert any(sh.has_text_frame and "Hello CubeNexua" in sh.text_frame.text for sh in prs.slides[0].shapes)


def test_nexua_document_spreadsheet_and_web_conversions(client: TestClient):
    # TXT -> PDF & DOCX
    f_txt = _upload(client, "notes.txt", b"Line one\nLine two", "text/plain")
    _run(client, "txt_to_pdf", f_txt)
    j_docx = _run(client, "txt_to_docx", f_txt)
    dl_docx = client.get(f"/api/files/{j_docx['result_file_id']}/download")
    f_docx = _upload(client, "notes.docx", dl_docx.content, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    _run(client, "docx_to_txt", f_docx)
    _run(client, "docx_to_html", f_docx)

    # Markdown -> HTML & DOCX
    f_md = _upload(client, "readme.md", b"# Heading\n\nParagraph text", "text/markdown")
    _run(client, "md_to_html", f_md)
    _run(client, "markdown_to_docx", f_md)

    # HTML -> PDF, DOCX, MD
    f_html = _upload(client, "page.html", b"<html><body><h1>Title</h1><p>Body</p></body></html>", "text/html")
    _run(client, "html_to_pdf", f_html)
    _run(client, "html_to_docx", f_html)
    _run(client, "html_to_md", f_html)

    # RTF -> PDF
    f_rtf = _upload(client, "doc.rtf", rb"{\rtf1\ansi Hello RTF}", "application/rtf")
    _run(client, "rtf_to_pdf", f_rtf)

    # CSV -> XLSX -> JSON -> XML -> JSON -> CSV
    f_csv = _upload(client, "data.csv", b"name,qty\nApple,5\nBanana,8\n", "text/csv")
    _run(client, "csv_to_pdf", f_csv)
    j_xlsx = _run(client, "csv_to_xlsx", f_csv)
    dl_xlsx = client.get(f"/api/files/{j_xlsx['result_file_id']}/download")
    wb = openpyxl.load_workbook(io.BytesIO(dl_xlsx.content))
    assert wb.active.cell(2, 1).value == "Apple"
    wb.close()

    f_xlsx = _upload(client, "data.xlsx", dl_xlsx.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    _run(client, "xlsx_to_csv", f_xlsx)
    _run(client, "xlsx_to_html", f_xlsx)
    j_json = _run(client, "xlsx_to_json", f_xlsx)
    dl_json = client.get(f"/api/files/{j_json['result_file_id']}/download")
    assert json.loads(dl_json.content)[0]["name"] == "Apple"

    f_json = _upload(client, "data.json", dl_json.content, "application/json")
    _run(client, "json_to_xlsx", f_json)
    _run(client, "json_to_csv", f_json)
    j_xml = _run(client, "json_to_xml", f_json)
    dl_xml = client.get(f"/api/files/{j_xml['result_file_id']}/download")
    f_xml = _upload(client, "data.xml", dl_xml.content, "application/xml")
    _run(client, "xml_to_json", f_xml)


def test_nexua_svg_ebook_and_ffmpeg_audio_video(client: TestClient):
    # SVG -> PNG & PNG -> SVG
    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40"><rect width="80" height="40" fill="#2563eb"/></svg>'
    f_svg = _upload(client, "box.svg", svg_bytes, "image/svg+xml")
    j_png = _run(client, "svg_to_png", f_svg)
    dl_png = client.get(f"/api/files/{j_png['result_file_id']}/download")
    f_png = _upload(client, "box.png", dl_png.content, "image/png")
    _run(client, "png_to_svg", f_png)

    # PDF -> EPUB -> PDF
    pdf_bytes = make_sample_pdf(["Ebook Chapter One"])
    f_pdf = _upload(client, "book.pdf", pdf_bytes, "application/pdf")
    j_epub = _run(client, "pdf_to_epub", f_pdf)
    dl_epub = client.get(f"/api/files/{j_epub['result_file_id']}/download")
    f_epub = _upload(client, "book.epub", dl_epub.content, "application/epub+zip")
    _run(client, "epub_to_pdf", f_epub)

    # WAV -> MP3 -> FLAC (real FFmpeg via imageio-ffmpeg)
    import wave as _wave
    wbuf = io.BytesIO()
    with _wave.open(wbuf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 8000)
    f_wav = _upload(client, "tone.wav", wbuf.getvalue(), "audio/wav")
    j_mp3 = _run(client, "wav_to_mp3", f_wav)
    dl_mp3 = client.get(f"/api/files/{j_mp3['result_file_id']}/download")
    f_mp3 = _upload(client, "tone.mp3", dl_mp3.content, "audio/mpeg")
    j_flac = _run(client, "mp3_to_flac", f_mp3)

    # FLAC upload -> MP3, and speech recognition with the Whisper model
    dl_flac = client.get(f"/api/files/{j_flac['result_file_id']}/download")
    _run(client, "flac_to_mp3", _upload(client, "tone.flac", dl_flac.content, "audio/flac"))
    _run(client, "audio_to_text", f_wav)


def test_avif_to_jpg(client: TestClient):
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buf, format="AVIF")
    j = _run(client, "avif_to_jpg", _upload(client, "pic.avif", buf.getvalue(), "image/avif"))
    dl = client.get(f"/api/files/{j['result_file_id']}/download")
    with Image.open(io.BytesIO(dl.content)) as out:
        assert out.format == "JPEG" and out.size == (40, 30)


def test_rar_to_zip_skips_symlinks(tmp_path):
    if not shutil.which("bsdtar"):
        pytest.skip("bsdtar not installed")
    # No free tool writes RAR; bsdtar detects the real format, so a tar exercises the same extraction path
    (tmp_path / "ok.txt").write_text("hello")
    (tmp_path / "leak.txt").symlink_to("/etc/passwd")
    archive = tmp_path / "a.rar"
    with tarfile.open(archive, "w") as tf:
        tf.add(tmp_path / "ok.txt", "ok.txt")
        tf.add(tmp_path / "leak.txt", "leak.txt")
    final, *_ = run_nexua_conversion("rar_to_zip", archive, tmp_path / "out", {})
    with zipfile.ZipFile(final) as zf:
        assert zf.namelist() == ["ok.txt"]
