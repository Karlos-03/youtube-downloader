import os
import re
from hashlib import sha256
from hmac import compare_digest

from flask import g, jsonify, request, send_from_directory


def configure_private_access(app):
    users = []
    for slot in (1, 2):
        name = os.environ.get(f'APP_USER_{slot}', '')
        password = os.environ.get(f'APP_PASSWORD_{slot}', '')
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', name):
            raise ValueError(f'Configura APP_USER_{slot} con letras, números, puntos, guiones o guiones bajos.')
        if not re.fullmatch(r'[!-~]{24,128}', password):
            raise ValueError(f'Configura APP_PASSWORD_{slot} con 24 a 128 caracteres ASCII sin espacios.')
        users.append((name, digest(name), digest(password)))
    if users[0][0].lower() == users[1][0].lower() or users[0][2] == users[1][2]:
        raise ValueError('Configura dos usuarios distintos con contraseñas diferentes.')

    frontend = app.config['FRONTEND_DIST']
    if not (frontend / 'index.html').is_file():
        raise ValueError('No se encontró el frontend compilado para el servicio privado.')

    @app.before_request
    def require_credentials():
        auth = request.authorization
        if auth and auth.type == 'basic':
            username_digest = digest(auth.username or '')
            password_digest = digest(auth.password or '')
            for name, expected_name, expected_password in users:
                if compare_digest(username_digest, expected_name) & compare_digest(password_digest, expected_password):
                    g.download_user = name
            if g.get('download_user'):
                if request.method == 'POST':
                    origin = request.headers.get('Origin')
                    secure_origin = 'https://' + request.host if os.environ.get('RENDER') == 'true' else request.host_url.rstrip('/')
                    if request.headers.get('Sec-Fetch-Site') in {'same-site', 'cross-site'} or (
                        origin is not None and origin != secure_origin
                    ):
                        return jsonify(error='La solicitud debe proceder de la aplicación.'), 403
                return None
        response = jsonify(error='Inicia sesión con una cuenta autorizada.')
        response.headers['WWW-Authenticate'] = 'Basic realm="YouTube Downloader", charset="UTF-8"'
        return response, 401

    @app.get('/')
    def index():
        return send_from_directory(frontend, 'index.html')

    @app.get('/assets/<path:filename>')
    def assets(filename):
        return send_from_directory(frontend / 'assets', filename)

    @app.get('/descarga.svg')
    def favicon():
        return send_from_directory(frontend, 'descarga.svg')


def digest(value):
    return sha256(value.encode('utf-8')).digest()
