import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def iso_expiry(days: int | None = None) -> str:
    d = days if days is not None else settings.FILE_RETENTION_DAYS
    return (utc_now() + timedelta(days=d)).isoformat()


def ensure_dirs() -> None:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.results_dir.mkdir(parents=True, exist_ok=True)


def init_db(db_path: Path | None = None) -> None:
    ensure_dirs()
    target = db_path or settings.db_path
    with sqlite3.connect(target) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY,
                owner_token_hash TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                storage_kind TEXT NOT NULL CHECK (storage_kind IN ('upload', 'result')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_files_owner ON files(owner_token_hash);
            CREATE INDEX IF NOT EXISTS idx_files_expires ON files(expires_at);

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                owner_token_hash TEXT NOT NULL,
                tool TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'done', 'failed', 'cancelled')),
                progress INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                input_file_ids TEXT NOT NULL DEFAULT '[]',
                result_file_id TEXT,
                result_meta TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_jobs_owner ON jobs(owner_token_hash);
            CREATE INDEX IF NOT EXISTS idx_jobs_expires ON jobs(expires_at);
            """
        )


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or settings.db_path
    conn = sqlite3.connect(target, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def insert_file(
    file_id: str,
    owner_token_hash: str,
    stored_name: str,
    display_name: str,
    mime_type: str,
    size_bytes: int,
    storage_kind: str,
    expires_at: str | None = None,
) -> dict[str, Any]:
    created_at = iso_now()
    exp = expires_at or iso_expiry()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO files (id, owner_token_hash, stored_name, display_name, mime_type, size_bytes, storage_kind, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (file_id, owner_token_hash, stored_name, display_name, mime_type, size_bytes, storage_kind, created_at, exp),
        )
    return {
        "id": file_id,
        "display_name": display_name,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "storage_kind": storage_kind,
        "created_at": created_at,
        "expires_at": exp,
    }


def get_file_for_owner(file_id: str, owner_token_hash: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM files WHERE id = ? AND owner_token_hash = ?",
            (file_id, owner_token_hash),
        ).fetchone()
    return dict(row) if row else None


def insert_job(
    job_id: str,
    owner_token_hash: str,
    tool: str,
    input_file_ids: list[str],
    expires_at: str | None = None,
) -> dict[str, Any]:
    created_at = iso_now()
    exp = expires_at or iso_expiry()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, owner_token_hash, tool, status, progress, message, input_file_ids, created_at, expires_at)
            VALUES (?, ?, ?, 'queued', 0, 'Queued', ?, ?, ?)
            """,
            (job_id, owner_token_hash, tool, json.dumps(input_file_ids), created_at, exp),
        )
    return {
        "id": job_id,
        "tool": tool,
        "status": "queued",
        "progress": 0,
        "message": "Queued",
        "input_file_ids": input_file_ids,
        "result_file_id": None,
        "result_meta": {},
        "created_at": created_at,
        "expires_at": exp,
    }


def update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress: int | None = None,
    message: str | None = None,
    result_file_id: str | None = None,
    result_meta: dict[str, Any] | None = None,
) -> None:
    fields: list[str] = []
    values: list[Any] = []
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if progress is not None:
        fields.append("progress = ?")
        values.append(progress)
    if message is not None:
        fields.append("message = ?")
        values.append(message)
    if result_file_id is not None:
        fields.append("result_file_id = ?")
        values.append(result_file_id)
    if result_meta is not None:
        fields.append("result_meta = ?")
        values.append(json.dumps(result_meta))
    if not fields:
        return
    values.append(job_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", values)


def get_job_for_owner(job_id: str, owner_token_hash: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE id = ? AND owner_token_hash = ?",
            (job_id, owner_token_hash),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["input_file_ids"] = json.loads(d["input_file_ids"])
    d["result_meta"] = json.loads(d["result_meta"])
    return d


def get_job_internal(job_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["input_file_ids"] = json.loads(d["input_file_ids"])
    d["result_meta"] = json.loads(d["result_meta"])
    return d


def list_recent_jobs(owner_token_hash: str) -> list[dict[str, Any]]:
    now = iso_now()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT j.*, f.display_name AS result_name, f.size_bytes AS result_size, f.mime_type AS result_mime
            FROM jobs j
            LEFT JOIN files f ON j.result_file_id = f.id
            WHERE j.owner_token_hash = ? AND j.expires_at > ?
            ORDER BY j.created_at DESC
            LIMIT 50
            """,
            (owner_token_hash, now),
        ).fetchall()
    results = []
    for row in rows:
        d = dict(row)
        d["input_file_ids"] = json.loads(d["input_file_ids"])
        d["result_meta"] = json.loads(d["result_meta"])
        results.append(d)
    return results


def delete_job_for_owner(job_id: str, owner_token_hash: str) -> list[dict[str, Any]]:
    job = get_job_for_owner(job_id, owner_token_hash)
    if not job:
        return []
    deleted_files: list[dict[str, Any]] = []
    with get_conn() as conn:
        if job.get("result_file_id"):
            frow = conn.execute(
                "SELECT * FROM files WHERE id = ? AND owner_token_hash = ?",
                (job["result_file_id"], owner_token_hash),
            ).fetchone()
            if frow:
                deleted_files.append(dict(frow))
                conn.execute("DELETE FROM files WHERE id = ?", (job["result_file_id"],))
        conn.execute("DELETE FROM jobs WHERE id = ? AND owner_token_hash = ?", (job_id, owner_token_hash))
    return deleted_files


def fetch_expired_records(now_iso: str | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    cutoff = now_iso or iso_now()
    with get_conn() as conn:
        file_rows = conn.execute("SELECT * FROM files WHERE expires_at <= ?", (cutoff,)).fetchall()
        job_rows = conn.execute("SELECT id FROM jobs WHERE expires_at <= ?", (cutoff,)).fetchall()
        conn.execute("DELETE FROM files WHERE expires_at <= ?", (cutoff,))
        conn.execute("DELETE FROM jobs WHERE expires_at <= ?", (cutoff,))
    return [dict(r) for r in file_rows], [r["id"] for r in job_rows]
