import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app import create_app
from tasks import Task


class PrivateAccessTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'assets').mkdir()
        (root / 'index.html').write_text('<script src="./assets/index.js"></script>')
        (root / 'assets' / 'index.js').write_text('fetch("/api/health")')
        self.alpha = ('alpha', token_urlsafe(32))
        self.beta = ('beta', token_urlsafe(32))
        env = patch.dict(os.environ, {
            'APP_USER_1': self.alpha[0], 'APP_PASSWORD_1': self.alpha[1],
            'APP_USER_2': self.beta[0], 'APP_PASSWORD_2': self.beta[1],
        })
        self.addCleanup(env.stop)
        env.start()
        self.settings = {
            'TESTING': True, 'PRIVATE_ACCESS': True, 'FRONTEND_DIST': root,
            'DOWNLOAD_DIR': root / 'downloads', 'MAX_VIDEO_HEIGHT': 720,
            'DOWNLOAD_WORKERS': 1, 'MAX_PENDING_TASKS': 2,
            'YOUTUBE_AUTHORIZED_VIDEO_IDS': {'fixture0001'},
        }
        app = create_app(self.settings)
        self.client = app.test_client()
        self.tasks = app.extensions['download_tasks']
        self.addCleanup(self.tasks.close)

    def test_requires_credentials_for_ui_assets_api_and_files(self):
        task = uuid4()
        for method, path in (
            ('GET', '/'), ('GET', '/assets/index.js'), ('GET', '/descarga.svg'),
            ('GET', '/api/health'), ('GET', '/api/preview'),
            ('POST', '/api/start-download'), ('GET', f'/api/status/{task}'),
            ('POST', f'/api/cancel/{task}'), ('HEAD', f'/api/download/{task}'),
            ('GET', f'/api/download/{task}'),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.open(path, method=method)
                self.assertEqual(response.status_code, 401)
                self.assertTrue(response.headers['WWW-Authenticate'].startswith('Basic '))
                self.assertTrue(response.cache_control.no_store)
        self.assertEqual(self.client.get('/', auth=(self.alpha[0], self.beta[1])).status_code, 401)
        for user in (self.alpha, self.beta):
            with self.client.get('/', auth=user) as response:
                self.assertIn(b'./assets/index.js', response.data)
            with self.client.get('/assets/index.js', auth=user) as response:
                self.assertIn(b'/api/health', response.data)

    def test_checks_origin_authorized_content_and_resolution(self):
        path = '/api/start-download'
        video = {'url': 'https://youtu.be/fixture0001', 'format': 'mp4'}
        with patch.object(self.tasks, 'submit', return_value=uuid4()) as submit, patch('app.missing_tools', return_value=[]):
            for headers in ({'Origin': 'https://example.test'}, {'Sec-Fetch-Site': 'same-site'}):
                self.assertEqual(self.client.post(path, auth=self.alpha, json=video, headers=headers).status_code, 403)
            unlisted = {**video, 'url': 'https://youtu.be/fixture0002'}
            self.assertEqual(self.client.post(path, auth=self.alpha, json=unlisted).status_code, 403)
            self.assertEqual(self.client.post(path, auth=self.alpha, json={**video, 'quality': 1080}).status_code, 400)
            submit.assert_not_called()
            response = self.client.post(path, auth=self.alpha, json={**video, 'quality': 720},
                                        base_url='https://service.test', headers={'Origin': 'https://service.test'})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(submit.call_args.kwargs['owner'], self.alpha[0])
        self.assertEqual(self.tasks.executor._max_workers, 1)

    def test_task_status_cancellation_and_download_are_scoped_to_creator(self):
        task_id = uuid4()
        folder = self.tasks.directory(task_id)
        folder.mkdir()
        (folder / 'archivo.mp3').write_bytes(b'media')
        self.tasks.tasks[task_id] = Task('mp3', owner=self.alpha[0], status='completado', filename='Muestra.mp3')
        for method, endpoint in [('GET', 'status'), ('POST', 'cancel'), ('GET', 'download'), ('HEAD', 'download')]:
            url = f'/api/{endpoint}/{task_id}'
            self.assertEqual(self.client.open(url, method=method, auth=self.beta).status_code, 404)
            with self.client.open(url, method=method, auth=self.alpha) as response:
                self.assertEqual(response.status_code, 200)
                if endpoint == 'download':
                    self.assertIn('Muestra.mp3', response.headers['Content-Disposition'])

    def test_fails_at_startup_if_a_credential_is_missing(self):
        with patch.dict(os.environ, APP_PASSWORD_2=''):
            with self.assertRaisesRegex(ValueError, 'APP_PASSWORD_2'):
                create_app(self.settings)
