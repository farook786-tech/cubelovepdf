import asyncio
import json
import logging
from typing import AsyncIterator

import valkey

from app.config import settings
from app.db import get_job_internal

logger = logging.getLogger("cubelovepdf.sse")

CANCEL_KEY_PREFIX = "clpdf:cancel:"
EVENT_CHANNEL_PREFIX = "clpdf:events:"


def _get_valkey_client() -> valkey.Valkey | None:
    if settings.CELERY_TASK_ALWAYS_EAGER:
        return None
    try:
        client = valkey.Valkey.from_url(settings.VALKEY_URL, decode_responses=True, socket_connect_timeout=0.5)
        client.ping()
        return client
    except Exception:
        return None


def publish_job_event(job_id: str, payload: dict) -> None:
    client = _get_valkey_client()
    if client is None:
        return
    try:
        client.publish(f"{EVENT_CHANNEL_PREFIX}{job_id}", json.dumps(payload))
    except Exception as exc:
        logger.debug("Valkey publish skipped: %s", type(exc).__name__)
    finally:
        try:
            client.close()
        except Exception:
            pass


def mark_job_cancelled(job_id: str) -> None:
    client = _get_valkey_client()
    if client is None:
        return
    try:
        client.setex(f"{CANCEL_KEY_PREFIX}{job_id}", 3600, "1")
    except Exception:
        pass
    finally:
        try:
            client.close()
        except Exception:
            pass


def is_job_cancelled(job_id: str) -> bool:
    job = get_job_internal(job_id)
    if job and job.get("status") == "cancelled":
        return True
    client = _get_valkey_client()
    if client is None:
        return False
    try:
        return bool(client.get(f"{CANCEL_KEY_PREFIX}{job_id}"))
    except Exception:
        return False
    finally:
        try:
            client.close()
        except Exception:
            pass


async def job_event_stream(job_id: str) -> AsyncIterator[str]:
    last_payload = ""
    while True:
        job = get_job_internal(job_id)
        if not job:
            yield f"event: error\ndata: {json.dumps({'detail': 'Job not found'})}\n\n"
            return

        payload = {
            "id": job["id"],
            "status": job["status"],
            "progress": job["progress"],
            "message": job["message"],
            "result_file_id": job["result_file_id"],
            "result_meta": job["result_meta"],
        }
        encoded = json.dumps(payload)
        if encoded != last_payload:
            last_payload = encoded
            yield f"data: {encoded}\n\n"

        if job["status"] in {"done", "failed", "cancelled"}:
            return

        await asyncio.sleep(0.35)
