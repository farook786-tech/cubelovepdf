# Cube tools

89 PDF, Office, image, data, video and audio tools for the CUBE team, running on our own server.
Employees just open the website in Chrome or Edge — nothing to install. Files stay on the server and are deleted after 5 days.

| Category | Tools | Examples |
|---|---|---|
| PDF | 14 | Merge, split, compress, OCR, protect, page numbers, watermark, edit, redact |
| Convert | 18 | PDF ↔ Word, Excel, PowerPoint, JPG/PNG, text, HTML, EPUB |
| Office | 17 | DOC → DOCX, DOCX ↔ ODT/RTF, XLS → XLSX, PPT → PPTX, slides → images |
| Images | 15 | JPG/PNG/WebP/HEIC/AVIF/SVG conversions, resize, AI upscale |
| Data | 11 | Excel ↔ CSV/JSON, JSON ↔ XML, Markdown ↔ HTML |
| Media | 13 | MP4/MOV/WebM/GIF, MP3/WAV/FLAC/M4A, compress video, speech to text (English/Tamil) |
| Files | 1 | RAR → ZIP |

**Universal drop:** drop or paste any file on the home page and it shows the tools that can open it.

---

## What the server needs

| | Minimum | Better for 20–100 people |
|---|---|---|
| CPU | 4 cores | 8 cores |
| Memory | 8 GB | 16 GB |
| Disk | 20 GB free | 50 GB free |
| Internet | During setup, and for daily virus-definition updates | same |

It runs as 6 Docker containers: `nginx` (website), `api`, `worker` (does the conversions), `beat` (hourly cleanup), `valkey` (job queue) and `clamav` (virus scan).
Only `nginx` is reachable from the network, and only `clamav` can reach the internet (for virus updates).

---

## Deploy on Linux (Ubuntu / Debian)

```bash
# 1. Install Docker (skip if `docker compose version` already works)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # then log out and back in

# 2. Get the code
git clone https://github.com/farook786-tech/cubelovepdf.git
cd cubelovepdf/docker

# 3. Settings: copy the example and set a random secret
cp .env.example .env
sed -i "s/^CSRF_SECRET=.*/CSRF_SECRET=$(openssl rand -hex 32)/" .env

# 4. HTTPS certificate. Use your IT team's certificate if you have one:
#    put it in certs/server.crt and certs/server.key. Otherwise make a self-signed one
#    (replace tools.cubeiitm.org with the server's name):
openssl req -x509 -nodes -days 825 -newkey rsa:2048 \
  -keyout certs/server.key -out certs/server.crt \
  -subj "/CN=tools.cubeiitm.org" -addext "subjectAltName=DNS:tools.cubeiitm.org,DNS:localhost"

# 5. Build and start (first build takes 10–20 minutes)
docker compose up --build -d

# 6. Let other computers in (if the firewall is on)
sudo ufw allow 80,443/tcp
```

Open `https://<server-name-or-ip>`.

---

## Deploy on Windows 10 / 11

1. **Install [Docker Desktop](https://www.docker.com/products/docker-desktop/)** (keep "Use WSL 2" ticked) and **[Git for Windows](https://git-scm.com/download/win)**. Restart, then start Docker Desktop and wait until it says *Engine running*.
2. **Give Docker enough memory.** Create the file `C:\Users\<you>\.wslconfig` with:
   ```ini
   [wsl2]
   memory=8GB
   processors=4
   ```
   then run `wsl --shutdown` in PowerShell and start Docker Desktop again.
3. **Open PowerShell** and run (one line at a time):
   ```powershell
   git clone --config core.autocrlf=false https://github.com/farook786-tech/cubelovepdf.git
   cd cubelovepdf\docker
   Copy-Item .env.example .env

   # make a random secret, then paste it into .env after CSRF_SECRET=
   docker run --rm alpine/openssl rand -hex 32
   notepad .env

   # HTTPS certificate (skip if IT gave you server.crt and server.key — copy them into the certs folder)
   docker run --rm -v "${PWD}/certs:/certs" alpine/openssl req -x509 -nodes -days 825 -newkey rsa:2048 -keyout /certs/server.key -out /certs/server.crt -subj "/CN=tools.cubeiitm.org" -addext "subjectAltName=DNS:tools.cubeiitm.org,DNS:localhost"

   docker compose up --build -d
   ```
4. **Let other computers in** (PowerShell *as Administrator*):
   ```powershell
   New-NetFirewallRule -DisplayName "Cube tools" -Direction Inbound -Protocol TCP -LocalPort 80,443 -Action Allow
   ```
5. Open `https://localhost` on this PC, or `https://<this-pc-name-or-ip>` from other PCs.

Notes for Windows:
- `core.autocrlf=false` keeps the files exactly as they are on GitHub (Windows line endings can break the settings file).
- If port 80 or 443 is already used (IIS, Skype, another web server), change `"80:80"` / `"443:443"` in `docker/docker-compose.yml` to e.g. `"8080:80"` / `"8443:443"` and open `https://<pc>:8443`.
- Docker Desktop is free for small organisations; larger ones need a paid licence. The free alternative is Ubuntu inside WSL 2 (`wsl --install -d Ubuntu`) and the Linux steps above.
- Windows Server: run it in a Linux virtual machine (Hyper-V) and follow the Linux steps.

---

## Check that it works

```bash
docker compose ps                                   # all 6 "Up", clamav "(healthy)" after 2–3 minutes
docker compose exec api pytest /app/tests -q        # built-in tests: should end with "passed"
```

Then open the site, drop a PDF on the home page and run **Merge PDF** or **Compress PDF or Image**.

## Update to a new version

```bash
cd cubelovepdf/docker
git pull
docker compose up --build -d
docker compose restart nginx      # avoids a "502 Bad Gateway" after the api restarts
```

## Settings (`docker/.env`)

Change a value, then run `docker compose up -d` to apply it.

| Setting | Default | What it does |
|---|---|---|
| `FILE_RETENTION_DAYS` | `5` | Days before uploads and results are deleted |
| `MAX_FILE_SIZE_MB` | `100` | Biggest file allowed. Above 100, also raise `client_max_body_size` in `docker/nginx.conf` |
| `JOB_TIME_LIMIT_SECONDS` | `300` | Longest a job may run (raise for long videos or big documents) |
| `RATE_LIMIT_UPLOADS` | `30/minute` | Uploads allowed per computer |
| `RATE_LIMIT_JOBS` | `60/minute` | Jobs allowed per computer |
| `CLAMAV_ENABLED` | `true` | Virus scan every upload |
| `CSRF_SECRET` | — | Random secret; must be set |

**More people at once:** each worker runs 4 jobs at a time. Raise `--concurrency=4` and the worker's `cpus` / `memory` in `docker/docker-compose.yml` (about 1 job per CPU core and 1 GB memory per job), or run more workers with `docker compose up -d --scale worker=2`.

## Problems

| You see | Do this |
|---|---|
| Browser says "Not secure" / "Your connection is not private" | Normal with a self-signed certificate: click *Advanced → Continue*. Ask IT for a real certificate to remove it. |
| `502 Bad Gateway` | `docker compose restart nginx` |
| "Security scanner unavailable" right after starting | Wait 2–3 minutes until `clamav` shows `(healthy)` |
| "Rate limit exceeded" | That computer sent too many files in one minute; wait a minute or raise the limits above |
| "This file took too long to process" | Raise `JOB_TIME_LIMIT_SECONDS` |
| Build fails with "could not resolve" / "no such host" | The server has no internet; it is needed for the build |
| Windows: `docker: command not found` / cannot connect | Start Docker Desktop and wait for *Engine running* |
| Port already in use | Change the ports (see Windows notes) |

## Folder layout

```
docker/      ← deploy from here: docker-compose.yml, .env.example, nginx.conf, certs/
backend/     Python API, worker and tests
frontend/    The website (React)
models/      AI upscale models (the speech model is downloaded during the build)
```

More detail on the security set-up is in [DEPLOYMENT.md](DEPLOYMENT.md).
