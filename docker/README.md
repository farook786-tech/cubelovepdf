# cubelovepdf Docker Bundle

All Docker configuration files needed to build and run the full `cubelovepdf` stack (90 tools, live SSE progress via Valkey, ClamAV virus scan, LibreOffice, Tesseract `eng`+`tam`, FFmpeg, and bundled Real-ESRGAN ONNX models) live in this `docker/` folder.

## Quick Start (Run inside `docker/`)

```bash
cd docker

# 1. Create .env and set a strong CSRF_SECRET
cp .env.example .env

# 2. Generate self-signed TLS certs for local/LAN testing (or place your own server.crt & server.key in ./certs)
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout certs/server.key -out certs/server.crt \
  -subj "/CN=localhost"

# 3. Build and start all 6 containers (nginx, api, worker, beat, valkey, clamav)
docker compose up --build -d
```

Open `https://localhost` in your browser.

## Verify All Tools Inside the Running Stack

```bash
docker compose exec api pytest /app/tests -v
```
