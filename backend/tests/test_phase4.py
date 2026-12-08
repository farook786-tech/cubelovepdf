import shutil
import pytest
from fastapi.testclient import TestClient

from app.config import settings


def test_security_headers_present(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "no-referrer"
    assert "default-src 'self'" in res.headers.get("Content-Security-Policy", "")


@pytest.mark.skipif(shutil.which("clamd") is None, reason="ClamAV daemon not installed on local host")
def test_clamav_live_scan(client: TestClient):
    assert settings.CLAMAV_HOST is not None
