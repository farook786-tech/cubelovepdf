FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    libreoffice-calc \
    libreoffice-impress \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-tam \
    qpdf \
    ffmpeg \
    libarchive-tools \
    libgomp1 \
    fonts-dejavu-core \
    fonts-liberation \
    fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 appuser

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Whisper speech model for Audio to Text (~470 MB, downloaded once at build time)
RUN python -c "from faster_whisper import download_model; download_model('small', output_dir='/app/models/whisper-small')" \
    && test -f /app/models/whisper-small/model.bin

COPY backend/app/ ./app/
COPY backend/tests/ ./tests/
COPY backend/fonts/ ./fonts/
COPY models/ /app/models/

ENV MODELS_DIR=/app/models \
    FONTS_DIR=/app/fonts

RUN mkdir -p /data/uploads /data/results && chown -R appuser:appuser /data /app

USER appuser

EXPOSE 8000
# Only nginx can reach the api (internal network), so trust its X-Forwarded-For: rate limits then count per user, not for everyone at once
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
