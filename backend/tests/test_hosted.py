from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from yt_dlp import YoutubeDL

from app import create_app
from tasks import Task


class HostedAccessTest(TestCase):
    origin = 'https://service.test'
    video = {'url': 'https://youtu.be/fixture0001', 'format': 'mp4'}

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'assets').mkdir()
        (root / 'index.html').write_text('<script src="./assets/index.js"></script>')
        (root / 'assets' / 'index.js').write_text('fetch("/api/health")')
        (root / 'descarga.svg').write_text('<svg/>')
        self.app = create_app({
            'TESTING': True, 'HOSTED_MODE': True, 'FRONTEND_DIST': root,
            'DOWNLOAD_DIR': root / 'downloads', 'MAX_VIDEO_HEIGHT': 720,
            'DOWNLOAD_WORKERS': 1, 'MAX_PENDING_TASKS': 2,
        })
        self.client = self.app.test_client()
        self.tasks = self.app.extensions['download_tasks']
        self.addCleanup(self.tasks.close)

    def test_frontend_assets_and_api_open_without_login(self):
        with patch('app.missing_tools', return_value=[]), patch('app.read_preview', return_value={'title': 'Muestra'}):
            for path in ('/', '/assets/index.js', '/descarga.svg', '/api/health',
                         '/api/preview?url=https://youtu.be/fixture0001'):
                with self.subTest(path=path), self.client.get(path, base_url=self.origin) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn('WWW-Authenticate', response.headers)
                    self.assertTrue(response.cache_control.no_store)
                    if path == '/':
                        cookie = response.headers['Set-Cookie']
                        for part in ('__Host-download_visitor=', 'Secure', 'HttpOnly', 'SameSite=Lax'):
                            self.assertIn(part, cookie)

    def test_checks_origin_confirmation_and_production_limits(self):
        path = '/api/start-download'
        confirmed = {**self.video, 'download_permission_confirmed': True}
        with patch.object(self.tasks, 'submit', return_value=uuid4()) as submit, patch('app.missing_tools', return_value=[]):
            for headers in ({'Origin': 'https://example.test'}, {'Sec-Fetch-Site': 'same-site'}):
                self.assertEqual(self.client.post(path, json=confirmed, headers=headers).status_code, 403)
            for data in (self.video, {**self.video, 'download_permission_confirmed': False},
                         {**self.video, 'download_permission_confirmed': 1}):
                self.assertEqual(self.client.post(path, json=data).status_code, 403)
            self.assertEqual(self.client.post(path, json={**confirmed, 'quality': 1080}).status_code, 400)
            submit.assert_not_called()
            response = self.client.post(path, json={**confirmed, 'quality': 720},
                                        base_url=self.origin, headers={'Origin': self.origin})
            self.assertEqual(response.status_code, 202)
            cookie = self.client.get_cookie('__Host-download_visitor', domain='service.test')
            self.assertEqual(submit.call_args.kwargs['owner'], cookie.value)
            submit.return_value = None
            response = self.client.post(path, base_url=self.origin, json=confirmed)
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.headers['Retry-After'], '30')
        self.assertEqual(self.tasks.max_pending, 2)

    def test_public_preview_does_not_expose_cached_technical_preview(self):
        path = '/api/preview'
        url = self.video['url']
        confirmed = {'url': url, 'download_permission_confirmed': True}
        with YoutubeDL({'quiet': True}) as downloader, patch(
            'preview.inspect_youtube', return_value=(downloader, {'title': 'Ficha técnica', 'duration': 12}),
        ) as inspect, patch('preview.public_metadata', return_value=(('Ficha pública', None, None, None), None)):
            self.assertEqual(self.client.post(path, json={'url': url}).status_code, 403)
            self.assertEqual(self.client.post(path, json=confirmed, headers={'Origin': 'https://example.test'}).status_code, 403)
            inspect.assert_not_called()
            result = self.client.post(path, base_url=self.origin, json=confirmed)
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.json['formats_verified'])
            result = self.client.get(path, query_string=confirmed)
            self.assertEqual(result.json['title'], 'Ficha pública')
            self.assertFalse(result.json['formats_verified'])
            inspect.assert_called_once()
            self.assertEqual(self.tasks.tasks, {})

    def test_task_is_scoped_to_browser_and_expires(self):
        task_id = uuid4()
        second_browser = self.app.test_client()
        with patch('app.missing_tools', return_value=[]), patch.object(self.tasks, 'submit', return_value=task_id) as submit:
            response = self.client.post('/api/start-download', base_url=self.origin,
                                        json={**self.video, 'download_permission_confirmed': True})
            self.assertEqual(response.status_code, 202)
        with second_browser.get('/', base_url=self.origin):
            pass
        folder = self.tasks.directory(task_id)
        folder.mkdir()
        (folder / 'archivo.mp3').write_bytes(b'media')
        self.tasks.tasks[task_id] = Task('mp3', owner=submit.call_args.kwargs['owner'],
                                         status='completado', filename='Muestra.mp3')
        for method, endpoint in [('GET', 'status'), ('POST', 'cancel'), ('GET', 'download'), ('HEAD', 'download')]:
            url = f'/api/{endpoint}/{task_id}'
            self.assertEqual(second_browser.open(url, base_url=self.origin, method=method).status_code, 404)
            with self.client.open(url, base_url=self.origin, method=method) as response:
                self.assertEqual(response.status_code, 200)
                if endpoint == 'download':
                    self.assertIn('Muestra.mp3', response.headers['Content-Disposition'])
        self.tasks.tasks[task_id].expires_at = monotonic() - 1
        self.assertEqual(self.client.get(f'/api/download/{task_id}', base_url=self.origin).status_code, 404)
        self.tasks.cleanup()
        self.assertFalse(folder.exists())
