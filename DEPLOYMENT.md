# cubelovepdf — Self-Hosted Company Server Deployment Guide

## 1. Prerequisites
- Linux server with Docker Engine & Docker Compose v2 (`docker compose`)
- TLS certificate (`server.crt` and `server.key`) in `nginx/certs/`

For an internal self-signed TLS certificate:
```bash
mkdir -p nginx/certs
openssl req -x509 -nodes -days 825 -newkey rsa:2048 \
  -keyout nginx/certs/server.key \
  -out nginx/certs/server.crt \
  -subj "/CN=cubelovepdf.internal"
```

## 2. Configuration
Copy `.env.example` to `.env` and set a strong `CSRF_SECRET`:
```bash
cp .env.example .env
# Edit .env: set CSRF_SECRET, MAX_FILE_SIZE_MB=100, COOKIE_SECURE=true, CLAMAV_ENABLED=true
```

## 3. Build & Run (Offline-Ready After Build)
1. Build images while connected to your package mirror/internet:
   ```bash
   docker compose build
   ```
2. Start the entire stack with one command:
   ```bash
   docker compose up -d
   ```
3. **Zero Internet at Runtime**:
   - The `api`, `worker`, `beat`, `valkey`, and `clamav` services run on the `internal: true` Docker network, which blocks all outbound internet access.
   - Only `nginx` sits on `edge` (ports `80`/`443`).
   - All frontend assets (`pdf.js`, icons, CSS) are bundled into the Nginx image with zero external CDNs or fonts.

## 4. Security Architecture
- **Non-root workers**: `api`, `worker`, and `beat` run as `uid 10001` (`appuser`) with `cap_drop: [ALL]` and `no-new-privileges:true`.
- **Resource limits**: Worker container is capped at 2 CPUs, 2 GB RAM, 128 PIDs, and 300s task time limit.
- **5-day auto-cleanup**: Celery Beat runs `cleanup_expired_files` every hour at minute `:00` to delete expired files and SQLite job rows.
- **Password privacy**: Protect/Unlock passwords are encrypted ephemerally in Valkey with a 180s TTL and deleted immediately on read (`GETDEL`). They are never written to SQLite, Celery task args, or logs.
- **Malware scanning**: ClamAV (`clamd`) scans every uploaded file before it is accepted. (In an air-gapped network, sync ClamAV `.cvd` definitions to the `clamav` container volume periodically.)
