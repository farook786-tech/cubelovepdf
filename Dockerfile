FROM node:22-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CELERY_TASK_ALWAYS_EAGER=true \
    CLAMAV_ENABLED=false \
    COOKIE_SECURE=true \
    MODELS_DIR=/app/models \
    FONTS_DIR=/app/fonts \
    DATA_DIR=/data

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
COPY backend/fonts/ ./fonts/
COPY models/ /app/models/
COPY --from=frontend-build /frontend/dist /app/static

RUN mkdir -p /data/uploads /data/results && chown -R appuser:appuser /data /app

USER appuser

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
