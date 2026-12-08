import io
from datetime import datetime, timedelta, timezone

import pikepdf
from fastapi.testclient import TestClient

from app.config import settings
from app.db import insert_file, insert_job
from app.main import app
from app.workers.tasks import cleanup_expired_files
from tests.conftest import csrf_headers, make_sample_pdf


def test_csrf_required_on_upload(client: TestClient):
    pdf_bytes = make_sample_pdf(["Page 1"])
    res = client.post(
        "/api/files/upload",
        files={"file": ("doc.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
    )
    assert res.status_code == 403


def test_reject_fake_pdf_and_oversized_file(client: TestClient):
    headers = csrf_headers(client)

    # Fake PDF (text bytes)
    bad = client.post(
        "/api/files/upload",
        headers=headers,
        files={"file": ("fake.pdf", io.BytesIO(b"not a real pdf"), "application/pdf")},
    )
    assert bad.status_code == 400

    # Oversized file (MAX_FILE_SIZE_MB = 1 in test)
    settings.MAX_FILE_SIZE_MB = 1
    big = b"%PDF-1.4\n" + (b"0" * (1024 * 1024 + 50))
    too_big = client.post(
        "/api/files/upload",
        headers=headers,
        files={"file": ("big.pdf", io.BytesIO(big), "application/pdf")},
    )
    assert too_big.status_code == 413


def test_merge_pdf_end_to_end_and_browser_isolation(client: TestClient):
    headers_a = csrf_headers(client)
    pdf1 = make_sample_pdf(["Doc1-P1", "Doc1-P2"])
    pdf2 = make_sample_pdf(["Doc2-P1"])

    up1 = client.post(
        "/api/files/upload",
        headers=headers_a,
        files={"file": ("first.pdf", io.BytesIO(pdf1), "application/pdf")},
    )
    up2 = client.post(
        "/api/files/upload",
        headers=headers_a,
        files={"file": ("second.pdf", io.BytesIO(pdf2), "application/pdf")},
    )
    assert up1.status_code == 200 and up2.status_code == 200
    f1, f2 = up1.json()["id"], up2.json()["id"]

    job_res = client.post(
        "/api/jobs",
        headers=headers_a,
        json={"tool": "merge", "input_file_ids": [f1, f2], "options": {}},
    )
    assert job_res.status_code == 200
    job_id = job_res.json()["id"]

    status_res = client.get(f"/api/jobs/{job_id}")
    assert status_res.status_code == 200
    job_data = status_res.json()
    assert job_data["status"] == "done"
    assert job_data["result_meta"]["pages"] == 3
    result_file_id = job_data["result_file_id"]

    # Download and inspect merged PDF
    dl = client.get(f"/api/files/{result_file_id}/download")
    assert dl.status_code == 200
    with pikepdf.open(io.BytesIO(dl.content)) as merged:
        assert len(merged.pages) == 3

    # SSE stream emits done event
    sse_res = client.get(f"/api/jobs/{job_id}/events")
    assert sse_res.status_code == 200
    assert '"status": "done"' in sse_res.text

    # Recent work lists this job
    recent = client.get("/api/jobs/recent")
    assert recent.status_code == 200
    assert any(j["id"] == job_id for j in recent.json())

    # Second browser gets 404 for job & files
    with TestClient(app) as client_b:
        client_b.get("/api/session")
        assert client_b.get(f"/api/jobs/{job_id}").status_code == 404
        assert client_b.get(f"/api/files/{result_file_id}/download").status_code == 404
        assert client_b.get(f"/api/jobs/{job_id}/events").status_code == 404
        assert client_b.delete(f"/api/jobs/{job_id}", headers=csrf_headers(client_b)).status_code == 404


def test_five_day_cleanup_deletes_expired_files_and_jobs():
    old_expiry = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    stored = "expired123.pdf"
    (settings.uploads_dir / stored).write_bytes(b"%PDF-1.4\n")
    insert_file(
        file_id="expired123",
        owner_token_hash="ownerhash",
        stored_name=stored,
        display_name="old.pdf",
        mime_type="application/pdf",
        size_bytes=9,
        storage_kind="upload",
        expires_at=old_expiry,
    )
    insert_job(
        job_id="oldjob123",
        owner_token_hash="ownerhash",
        tool="merge",
        input_file_ids=["expired123"],
        expires_at=old_expiry,
    )

    res = cleanup_expired_files()
    assert res["expired_files"] >= 1
    assert res["expired_jobs"] >= 1
    assert not (settings.uploads_dir / stored).exists()
