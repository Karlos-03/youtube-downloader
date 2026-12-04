FROM node:24.23.0-trixie-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.js frontend/svelte.config.js ./
COPY frontend/src/ ./src/
COPY frontend/public/ ./public/
ENV VITE_API_BASE_URL=/api
RUN npm run build

FROM python:3.14.10-slim-trixie

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libatomic1 && \
    rm -rf /var/lib/apt/lists/*
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOWNLOAD_DIR=/app/downloads HOSTED_MODE=1

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m pip check && python -m yt_dlp --version
COPY backend/app.py backend/media.py backend/preview.py backend/tasks.py backend/worker.py ./
COPY --from=frontend /build/dist/ ./frontend/

RUN useradd --system --user-group --no-create-home downloader && \
    install -d -o downloader -g downloader /app/downloads
USER downloader
RUN python -c 'from media import missing_tools; missing = missing_tools(); missing and exit("Dependencias multimedia incompatibles: " + ", ".join(missing))'

EXPOSE 10000
# El registro en memoria se comparte entre los hilos de un solo proceso.
CMD ["sh", "-c", "printf 'yt-dlp instalado: ' && python -m yt_dlp --version && exec gunicorn --no-control-socket --bind 0.0.0.0:${PORT:-10000} --workers 1 --worker-class gthread --threads 4 app:app"]
