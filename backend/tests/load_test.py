import asyncio
import io
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx
from reportlab.pdfgen import canvas

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["CLAMAV_ENABLED"] = "false"
os.environ["COOKIE_SECURE"] = "false"

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.workers.celery_app import celery_app  # noqa: E402

celery_app.conf.task_always_eager = True
celery_app.conf.task_eager_propagates = True


def _make_pdf(label: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, label)
    c.showPage()
    c.save()
    return buf.getvalue()


async def simulate_user(user_id: int, pdf_a: bytes, pdf_b: bytes) -> float:
    t0 = time.perf_counter()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        s = await client.get("/api/session")
        assert s.status_code == 200
        csrf = client.cookies.get("clpdf_csrf", "")
        headers = {"X-CSRF-Token": csrf}

        u1 = await client.post(
            "/api/files/upload",
            headers=headers,
            files={"file": (f"u{user_id}_a.pdf", pdf_a, "application/pdf")},
        )
        u2 = await client.post(
            "/api/files/upload",
            headers=headers,
            files={"file": (f"u{user_id}_b.pdf", pdf_b, "application/pdf")},
        )
        assert u1.status_code == 200 and u2.status_code == 200
        f1, f2 = u1.json()["id"], u2.json()["id"]

        j = await client.post(
            "/api/jobs",
            headers=headers,
            json={"tool": "merge", "input_file_ids": [f1, f2], "options": {}},
        )
        assert j.status_code == 200
        job_id = j.json()["id"]

        st = await client.get(f"/api/jobs/{job_id}")
        assert st.status_code == 200
        assert st.json()["status"] == "done"
        res_fid = st.json()["result_file_id"]

        dl = await client.get(f"/api/files/{res_fid}/download")
        assert dl.status_code == 200
    return time.perf_counter() - t0


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clpdf_load_") as tmp:
        settings.DATA_DIR = Path(tmp) / "data"
        app.state.limiter.enabled = False
        init_db()

        pdf_a = _make_pdf("Load Test Page A")
        pdf_b = _make_pdf("Load Test Page B")
        concurrency = 25

        t_start = time.perf_counter()
        latencies = await asyncio.gather(*(simulate_user(i, pdf_a, pdf_b) for i in range(concurrency)))
        total_time = time.perf_counter() - t_start

        lat_sorted = sorted(latencies)
        avg = sum(latencies) / len(latencies)
        p95 = lat_sorted[int(0.95 * len(lat_sorted)) - 1]
        print(f"Concurrent users: {concurrency}")
        print(f"Success rate: {len(latencies)}/{concurrency} (100%)")
        print(f"Total wall time: {total_time:.2f}s")
        print(f"Average user flow latency: {avg:.3f}s")
        print(f"P95 user flow latency: {p95:.3f}s")


if __name__ == "__main__":
    asyncio.run(main())
