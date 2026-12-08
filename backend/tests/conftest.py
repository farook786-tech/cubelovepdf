import io
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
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


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path):
    settings.DATA_DIR = tmp_path / "data"
    settings.MAX_FILE_SIZE_MB = 10
    app.state.limiter.reset()
    init_db()
    yield
    settings.MAX_FILE_SIZE_MB = 100


@pytest.fixture()
def client():
    with TestClient(app) as c:
        c.get("/api/session")
        yield c


def make_sample_pdf(pages: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for text in pages:
        c.setFont("Helvetica", 14)
        c.drawString(72, 720, text)
        c.showPage()
    c.save()
    return buf.getvalue()


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("clpdf_csrf", "")
    return {"X-CSRF-Token": token}
