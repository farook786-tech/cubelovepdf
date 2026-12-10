# Cube tools — security set-up

Step-by-step install for Linux and Windows is in [README.md](README.md). This page explains how the stack is protected.

## Network
- Only `nginx` is published (ports `80` → redirect, `443` → HTTPS). It serves the website and forwards `/api/` to `api`.
- `api`, `worker`, `beat` and `valkey` sit on the `internal` Docker network, which has **no internet access**.
- `clamav` is also on the `updates` network so it can download new virus definitions (freshclam, several times a day). Nothing else can reach the internet.
- Fonts, icons and pdf.js are bundled into the site: no outside CDNs.
- The speech model and Python packages are downloaded once at build time.

## Containers
- `api`, `worker` and `beat` run as non-root user `appuser` (uid 10001) with `cap_drop: [ALL]` and `no-new-privileges`.
- Limits: `api` 1 CPU / 1 GB; `worker` 2 CPUs / 2 GB / 128 processes, with `init: true` so finished LibreOffice helpers are cleaned up.
- Each job may run for `JOB_TIME_LIMIT_SECONDS` (default 300). LibreOffice / ffmpeg are stopped at that limit, or straight away when the user presses Cancel.

## Files and privacy
- Every upload is checked: real file type (not just the name), size limit (`MAX_FILE_SIZE_MB`), and a ClamAV virus scan.
- Each browser session only sees its own files and jobs.
- `beat` deletes files and job records older than `FILE_RETENTION_DAYS` (default 5) every hour.
- Passwords for **Protect PDF** are kept only in memory (Valkey, 180 s, deleted on first read) — never in the database, task arguments or logs.
- Rate limits count per computer: `RATE_LIMIT_UPLOADS` (30/minute) and `RATE_LIMIT_JOBS` (60/minute). nginx passes the real client address and overwrites any address the browser sends.
