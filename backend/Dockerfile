FROM node:24.23.0-trixie-slim AS javascript
FROM python:3.14.10-slim-trixie

ARG FFMPEG_VERSION=7:7.1.5-0+deb13u1
RUN apt-get update && \
    apt-get install -y --no-install-recommends "ffmpeg=${FFMPEG_VERSION}" && \
    rm -rf /var/lib/apt/lists/*
COPY --from=javascript /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOWNLOAD_DIR=/app/downloads

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY app.py media.py tasks.py ./

RUN useradd --system --user-group --no-create-home downloader && \
    install -d -o downloader -g downloader /app/downloads
USER downloader
RUN python -c 'from media import missing_tools; missing = missing_tools(); missing and exit("Dependencias multimedia incompatibles: " + ", ".join(missing))'

EXPOSE 10000
# El registro en memoria se comparte entre los hilos de un solo proceso.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-10000} --workers 1 --worker-class gthread --threads 4 app:app"]
