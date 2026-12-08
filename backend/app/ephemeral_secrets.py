import base64
import hashlib
import threading

import valkey
from cryptography.fernet import Fernet

from app.config import settings

_LOCK = threading.Lock()
_MEMORY_SECRETS: dict[str, bytes] = {}


def _derive_fernet(job_id: str) -> Fernet:
    raw = hashlib.sha256(f"{settings.CSRF_SECRET}:{job_id}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def store_ephemeral_secret(job_id: str, secret: str) -> None:
    if not secret:
        return
    token = _derive_fernet(job_id).encrypt(secret.encode("utf-8"))
    if settings.CELERY_TASK_ALWAYS_EAGER:
        with _LOCK:
            _MEMORY_SECRETS[job_id] = token
        return
    try:
        client = valkey.Valkey.from_url(settings.VALKEY_URL, socket_connect_timeout=0.5)
        client.setex(f"clpdf:secret:{job_id}", 180, token)
        client.close()
        return
    except Exception:
        with _LOCK:
            _MEMORY_SECRETS[job_id] = token


def pop_ephemeral_secret(job_id: str) -> str | None:
    token: bytes | None = None
    if settings.CELERY_TASK_ALWAYS_EAGER:
        with _LOCK:
            token = _MEMORY_SECRETS.pop(job_id, None)
    else:
        try:
            client = valkey.Valkey.from_url(settings.VALKEY_URL, socket_connect_timeout=0.5)
            token = client.getdel(f"clpdf:secret:{job_id}")
            client.close()
        except Exception:
            with _LOCK:
                token = _MEMORY_SECRETS.pop(job_id, None)

    if not token:
        return None
    return _derive_fernet(job_id).decrypt(token).decode("utf-8")
