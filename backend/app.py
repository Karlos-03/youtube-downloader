import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

from media import FORMATS, missing_tools
from tasks import DownloadTasks


YOUTUBE_HOSTS = {
    'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com',
    'youtu.be', 'www.youtu.be', 'www.youtube-nocookie.com', 'youtube-nocookie.com',
}
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
DEFAULT_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173'
DOWNLOAD_SETTINGS = {
    'DOWNLOAD_WORKERS': (2, 1, 4),
    'MAX_PENDING_TASKS': (4, 1, 16),
    'MAX_TRACKED_TASKS': (24, 1, 24),
    'DOWNLOAD_TTL_SECONDS': (900, 1, 3600),
    'MAX_VIDEO_HEIGHT': (1080, 144, 1080),
}


def download_setting(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if not minimum <= value <= maximum:
        raise ValueError(f'{name} debe ser un entero entre {minimum} y {maximum}.')
    return value


def youtube_video_url(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > 2048 or any(char.isspace() for char in value):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname
        if url.scheme not in {'http', 'https'} or host not in YOUTUBE_HOSTS or url.netloc.lower() != host:
            return None
        parts = url.path.strip('/').split('/')
        if host in {'youtu.be', 'www.youtu.be'} and len(parts) == 1:
            video_id = parts[0]
        elif parts == ['watch'] and 'youtube-nocookie.com' not in host:
            ids = parse_qs(url.query, max_num_fields=50).get('v', [])
            video_id = ids[0] if len(ids) == 1 else ''
        elif len(parts) == 2 and parts[0] in {'shorts', 'live', 'embed', 'v'}:
            video_id = parts[1]
        else:
            return None
    except ValueError:
        return None
    if VIDEO_ID.fullmatch(video_id):
        return f'https://www.youtube.com/watch?v={video_id}'
    return None


def create_app(config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=4096,
        DOWNLOAD_DIR=Path(__file__).resolve().parent / 'downloads',
        CORS_ORIGINS=os.environ.get('CORS_ORIGINS', '' if os.environ.get('RENDER') == 'true' else DEFAULT_ORIGINS),
        CLEANUP_INTERVAL_SECONDS=30,
        **{name: download_setting(name, *limits) for name, limits in DOWNLOAD_SETTINGS.items()},
    )
    if os.environ.get('DOWNLOAD_DIR'):
        app.config['DOWNLOAD_DIR'] = os.environ['DOWNLOAD_DIR']
    if config:
        app.config.update(config)
    if not app.config['DOWNLOAD_WORKERS'] <= app.config['MAX_PENDING_TASKS'] <= app.config['MAX_TRACKED_TASKS']:
        raise ValueError('Configura DOWNLOAD_WORKERS <= MAX_PENDING_TASKS <= MAX_TRACKED_TASKS.')

    origins = [origin.strip() for origin in app.config['CORS_ORIGINS'].split(',') if origin.strip()]
    if not all(re.fullmatch(r'https?://(?:\[[\da-fA-F:]+\]|[\w.-]+)(?::\d+)?', origin) for origin in origins):
        raise ValueError('CORS_ORIGINS debe incluir orígenes HTTP(S) concretos, separados por comas.')
    # Anchoring the patterns also forces Vary: Origin for a single configured origin.
    CORS(app, resources={r'/api/.*': {
        'origins': [re.compile(rf'^{re.escape(origin)}$') for origin in origins],
        'methods': ['GET', 'HEAD', 'POST', 'OPTIONS'],
        'allow_headers': ['Content-Type'],
        'max_age': 600,
    }}, always_send=False)

    tasks = DownloadTasks(app.config, app.logger)
    app.extensions['download_tasks'] = tasks

    @app.after_request
    def disable_api_cache(response):
        if request.path.startswith('/api/'):
            response.cache_control.no_store = True
            response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.errorhandler(413)
    def payload_too_large(_error):
        return jsonify(error='La solicitud es demasiado grande.'), 413

    @app.errorhandler(500)
    def internal_error(_error):
        return jsonify(error='Ocurrió un error interno. Inténtalo de nuevo más tarde.'), 500

    @app.get('/api/health')
    def health():
        unavailable = missing_tools()
        if unavailable:
            return jsonify(status='error', error='Faltan dependencias del servidor.', missing=unavailable), 503
        return jsonify(status='ok')

    @app.post('/api/start-download')
    def start_download():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Envía la URL y el formato como JSON.'), 400

        url = youtube_video_url(data.get('url'))
        if not url:
            return jsonify(error='Introduce un enlace válido a un video individual de YouTube.'), 400
        format_type = data.get('format')
        if not isinstance(format_type, str) or format_type not in FORMATS:
            return jsonify(error='Elige un formato válido: MP3, M4A o MP4.'), 400
        if missing_tools():
            return jsonify(error='El servidor de descargas no está disponible en este momento.'), 503

        task_id = tasks.submit(url, format_type)
        if task_id is None:
            response = jsonify(error='El servidor de descargas está ocupado. Inténtalo más tarde.')
            response.headers['Retry-After'] = '30'
            return response, 429
        return jsonify(task_id=str(task_id)), 202

    @app.get('/api/status/<uuid:task_id>')
    def get_status(task_id: UUID):
        task = tasks.status(task_id)
        if task is None:
            return jsonify(error='La tarea no existe o ha caducado.'), 404
        return jsonify(task)

    @app.get('/api/download/<uuid:task_id>')
    def download_file(task_id: UUID):
        file = tasks.open_download(task_id)
        if file is None:
            return jsonify(error='El archivo no está listo o ha caducado.'), 404
        path, filename, mimetype = file
        try:
            response = send_from_directory(
                path.parent, path.name, as_attachment=True, download_name=filename, mimetype=mimetype,
            )
        except Exception:
            tasks.release_download(task_id)
            raise
        # Keep the file available until the server has finished streaming it.
        response.direct_passthrough = False
        response.call_on_close(lambda: tasks.release_download(task_id))
        return response

    @app.errorhandler(404)
    def not_found(_error):
        return jsonify(error='El recurso solicitado no existe o ha caducado.'), 404

    return app


app = create_app()

if __name__ == '__main__':
    app.run(host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', '5000')))
