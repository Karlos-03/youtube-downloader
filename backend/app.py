import os
import re
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

from media import FORMATS, M4A_BITRATES, MP3_BITRATES, VIDEO_HEIGHTS, missing_tools
from preview import PreviewCache, PreviewError, available_qualities, read_preview
from tasks import DownloadTasks


YOUTUBE_HOSTS = {
    'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com',
    'youtu.be', 'www.youtu.be', 'www.youtube-nocookie.com', 'youtube-nocookie.com',
}
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
VISITOR_ID = re.compile(r'[A-Za-z0-9_-]{43}')
APPROVAL_CODE = re.compile(r'[!-~]{32,128}')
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
    app = Flask(__name__, static_folder=None)
    on_render = os.environ.get('RENDER') == 'true'
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=4096,
        DOWNLOAD_DIR=Path(__file__).resolve().parent / 'downloads',
        FRONTEND_DIST=Path(__file__).resolve().parent / 'frontend',
        HOSTED_MODE=on_render or os.environ.get('HOSTED_MODE') == '1',
        CORS_ORIGINS=os.environ.get('CORS_ORIGINS', DEFAULT_ORIGINS),
        YOUTUBE_DATA_API_KEY=os.environ.get('YOUTUBE_DATA_API_KEY', '').strip(),
        VIDEO_APPROVAL_CODE=os.environ.get('VIDEO_APPROVAL_CODE', ''),
        YOUTUBE_AUTHORIZED_VIDEO_IDS=frozenset(
            value.strip() for value in os.environ.get('YOUTUBE_AUTHORIZED_VIDEO_IDS', '').split(',')
            if VIDEO_ID.fullmatch(value.strip())
        ),
        CLEANUP_INTERVAL_SECONDS=30,
        **{name: download_setting(name, *limits) for name, limits in DOWNLOAD_SETTINGS.items()},
    )
    if os.environ.get('DOWNLOAD_DIR'):
        app.config['DOWNLOAD_DIR'] = os.environ['DOWNLOAD_DIR']
    if config:
        app.config.update(config)
    if not app.config['DOWNLOAD_WORKERS'] <= app.config['MAX_PENDING_TASKS'] <= app.config['MAX_TRACKED_TASKS']:
        raise ValueError('Configura DOWNLOAD_WORKERS <= MAX_PENDING_TASKS <= MAX_TRACKED_TASKS.')

    hosted = app.config['HOSTED_MODE']
    approval_code = app.config['VIDEO_APPROVAL_CODE']
    if approval_code and not APPROVAL_CODE.fullmatch(approval_code):
        raise ValueError('VIDEO_APPROVAL_CODE debe tener de 32 a 128 caracteres ASCII sin espacios.')
    if hosted:
        frontend = app.config['FRONTEND_DIST']
        if not (frontend / 'index.html').is_file():
            raise ValueError('No se encontró el frontend compilado para el servicio.')

        @app.before_request
        def reject_cross_origin_post():
            if request.method != 'POST':
                return None
            origin = request.headers.get('Origin')
            expected_origin = 'https://' + request.host if on_render else request.host_url.rstrip('/')
            if request.headers.get('Sec-Fetch-Site') in {'same-site', 'cross-site'} or (
                origin is not None and origin != expected_origin
            ):
                return jsonify(error='La solicitud debe proceder de la aplicación.'), 403

        @app.get('/')
        def index():
            response = send_from_directory(frontend, 'index.html')
            if visitor_id() is None:
                set_visitor_cookie(response, token_urlsafe(32))
            return response

        @app.get('/assets/<path:filename>')
        def assets(filename):
            return send_from_directory(frontend / 'assets', filename)

        @app.get('/descarga.svg')
        def favicon():
            return send_from_directory(frontend, 'descarga.svg')

    def secure_cookie():
        return on_render or request.is_secure

    def cookie_name():
        return '__Host-download_visitor' if secure_cookie() else 'download_visitor'

    def visitor_id():
        value = request.cookies.get(cookie_name(), '') if hosted else ''
        return value if VISITOR_ID.fullmatch(value) else None

    def set_visitor_cookie(response, value):
        response.set_cookie(cookie_name(), value, httponly=True, secure=secure_cookie(), samesite='Lax')

    origins = [] if hosted else [
        origin.strip() for origin in app.config['CORS_ORIGINS'].split(',') if origin.strip()
    ]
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
    previews = PreviewCache()
    app.extensions['download_tasks'] = tasks

    @app.after_request
    def disable_api_cache(response):
        if hosted or request.path.startswith('/api/'):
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

    @app.get('/api/preview')
    def preview():
        url = youtube_video_url(request.args.get('url'))
        if not url:
            return jsonify(error='Introduce un enlace válido a un video individual de YouTube.'), 400
        video_id = url.rsplit('=', 1)[1]
        try:
            return jsonify(previews.get(video_id, lambda: read_preview(
                url, video_id, app.config['YOUTUBE_DATA_API_KEY'], app.config['YOUTUBE_AUTHORIZED_VIDEO_IDS'],
                app.config['MAX_VIDEO_HEIGHT'], app.logger,
            )))
        except PreviewError as exc:
            return jsonify(error=str(exc), qualities=available_qualities(None, app.config['MAX_VIDEO_HEIGHT'])), exc.status

    @app.post('/api/start-download')
    def start_download():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Envía la URL y el formato como JSON.'), 400

        url = youtube_video_url(data.get('url'))
        if not url:
            return jsonify(error='Introduce un enlace válido a un video individual de YouTube.'), 400
        if hosted and url.rsplit('=', 1)[1] not in app.config['YOUTUBE_AUTHORIZED_VIDEO_IDS']:
            if not approval_code:
                return jsonify(error='Este video no está autorizado para descargar en este servicio.'), 403
            code = data.get('video_approval_code')
            if code is None:
                return jsonify(code='video_approval_required', error='Confirma el permiso de descarga para este video.'), 403
            if not isinstance(code, str) or not APPROVAL_CODE.fullmatch(code) or not compare_digest(code, approval_code):
                return jsonify(code='video_approval_required', error='El código de autorización es incorrecto.'), 403
            if data.get('download_permission_confirmed') is not True:
                return jsonify(code='video_approval_required', error='Confirma que tienes permiso para descargar y convertir este video.'), 403
        format_type = data.get('format')
        if not isinstance(format_type, str) or format_type not in FORMATS:
            return jsonify(error='Elige un formato válido: MP3, M4A o MP4.'), 400
        quality = data.get('quality')
        if quality is not None:
            allowed = {'mp3': MP3_BITRATES, 'm4a': (96, *M4A_BITRATES), 'mp4': VIDEO_HEIGHTS}
            if type(quality) is not int or quality not in allowed[format_type]:
                return jsonify(error='La calidad solicitada no es válida para este formato.'), 400
            if format_type == 'mp4' and quality > app.config['MAX_VIDEO_HEIGHT']:
                return jsonify(error='La resolución supera el límite configurado en el servidor.'), 400
        if missing_tools():
            return jsonify(error='El servidor de descargas no está disponible en este momento.'), 503

        visitor = visitor_id()
        owner = (visitor or token_urlsafe(32)) if hosted else None
        task_id = tasks.submit(url, format_type, quality, owner=owner)
        if task_id is None:
            response = jsonify(error='El servidor de descargas está ocupado. Inténtalo más tarde.')
            response.headers['Retry-After'] = '30'
            return response, 429
        response = jsonify(task_id=str(task_id))
        if hosted and visitor is None:
            set_visitor_cookie(response, owner)
        return response, 202

    @app.get('/api/status/<uuid:task_id>')
    def get_status(task_id: UUID):
        task = tasks.status(task_id, owner=visitor_id())
        if task is None:
            return jsonify(error='La tarea no existe o ha caducado.'), 404
        return jsonify(task)

    @app.post('/api/cancel/<uuid:task_id>')
    def cancel_download(task_id: UUID):
        status = tasks.cancel(task_id, owner=visitor_id())
        if status is None:
            return jsonify(error='La tarea no existe o ha caducado.'), 404
        return jsonify(status=status), 202 if status == 'cancelando' else 200

    @app.get('/api/download/<uuid:task_id>')
    def download_file(task_id: UUID):
        file = tasks.open_download(task_id, owner=visitor_id())
        if file is None:
            return jsonify(error='El archivo ha caducado o ya no está disponible. Inicia otra descarga.'), 404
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
