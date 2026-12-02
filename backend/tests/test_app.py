import json
import os
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from time import monotonic, sleep, time
from unittest.mock import patch
from uuid import UUID, uuid4

from app import create_app, youtube_video_url
from tests.fixture_server import AUDIO_URL, ERROR_URL, FIXTURE_URL, MERGE_URL, synthetic_youtube


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app({
            'TESTING': True,
            'DOWNLOAD_DIR': self.folder,
            'CORS_ORIGINS': 'http://localhost:5173',
            'DOWNLOAD_TTL_SECONDS': 5,
            'CLEANUP_INTERVAL_SECONDS': 0.1,
        })
        self.manager = self.app.extensions['download_tasks']
        self.addCleanup(self.manager.close)
        self.client = self.app.test_client()

    def start(self, url=FIXTURE_URL, format_type='mp3'):
        response = self.client.post('/api/start-download', json={'url': url, 'format': format_type})
        self.assertEqual(response.status_code, 202, response.get_json())
        return response.json['task_id']

    def wait_for_result(self, task_id, observed=None):
        deadline = monotonic() + 35
        while monotonic() < deadline:
            status = self.client.get(f'/api/status/{task_id}').json
            if observed is not None:
                observed.append(status)
            if status['status'] in {'completado', 'error'}:
                return status
            sleep(0.02)
        self.fail('La tarea no terminó a tiempo.')

    def test_health_and_invalid_inputs(self):
        self.assertEqual(self.client.get('/api/health').json, {'status': 'ok'})
        for url in ('https://example.org/video', 'https://www.youtube.com/playlist?list=x',
                    'https://www.youtube.com/watch?v=mal', 12):
            with self.subTest(url=url):
                self.assertEqual(self.client.post('/api/start-download', json={'url': url, 'format': 'mp3'}).status_code, 400)
        for format_type in ('wav', [], None):
            with self.subTest(format_type=format_type):
                self.assertEqual(self.client.post('/api/start-download', json={'url': FIXTURE_URL, 'format': format_type}).status_code, 400)
        self.assertEqual(self.client.post('/api/start-download', json=['invalid']).status_code, 400)
        self.assertEqual(self.client.post('/api/start-download', data='{' * 5000,
                                         content_type='application/json').status_code, 413)
        self.assertEqual(self.client.get(f'/api/status/{uuid4()}').status_code, 404)
        self.assertEqual(self.client.get('/api/download/no-es-uuid').status_code, 404)
        self.assertEqual(youtube_video_url('https://youtu.be/fixture0001?t=12'), FIXTURE_URL)
        self.assertEqual(youtube_video_url('https://m.youtube.com/shorts/fixture0001?si=a'), FIXTURE_URL)
        self.assertEqual(youtube_video_url(f'{FIXTURE_URL}&list=PL-test'), FIXTURE_URL)

    def test_cors(self):
        headers = {'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type'}
        allowed = self.client.options('/api/start-download', headers={**headers, 'Origin': 'http://localhost:5173'})
        denied = self.client.options('/api/start-download', headers={**headers, 'Origin': 'http://localhost:9999'})
        self.assertEqual(allowed.headers['Access-Control-Allow-Origin'], 'http://localhost:5173')
        self.assertNotIn('Access-Control-Allow-Origin', denied.headers)

    def test_conversion_delivery_and_progress(self):
        with synthetic_youtube():
            for fmt, url, mime, container, expected_codecs in (
                ('mp3', FIXTURE_URL, 'audio/mpeg', 'mp3', {'mp3'}),
                ('m4a', FIXTURE_URL, 'audio/mp4', 'mov', {'aac'}),
                ('m4a', AUDIO_URL, 'audio/mp4', 'mov', {'aac'}),
                ('mp4', FIXTURE_URL, 'video/mp4', 'mov', {'h264', 'aac'}),
                ('mp4', MERGE_URL, 'video/mp4', 'mov', {'h264', 'aac'}),
                ('m4a', MERGE_URL, 'audio/mp4', 'mov', {'aac'}),
            ):
                with self.subTest(format=fmt, url=url):
                    task_id = self.start(url, fmt)
                    observed = []
                    result = self.wait_for_result(task_id, observed)
                    self.assertEqual(result, {'status': 'completado', 'progress': 100, 'filename': f'Muestra sintética.{fmt}'})
                    states = [status['status'] for status in observed]
                    self.assertIn('descargando', states)
                    progress = [status['progress'] for status in observed]
                    self.assertEqual(progress, sorted(progress))
                    self.assertTrue(all(percent < 100 for percent in progress[:-1]))
                    download_path = f'/api/download/{task_id}'
                    with self.client.head(download_path) as head:
                        self.assertEqual(head.status_code, 200)
                    with self.client.get(download_path) as response:
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.content_type, mime)
                        self.assertIn(f'filename*=UTF-8\'\'Muestra%20sint%C3%A9tica.{fmt}', response.headers['Content-Disposition'])
                        self.assertIn('no-store', response.headers['Cache-Control'])
                        output = self.folder / f'preview.{fmt}'
                        output.write_bytes(response.data)
                    meta = json.loads(subprocess.check_output([
                        'ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(output),
                    ]))
                    self.assertIn(container, meta['format']['format_name'].split(','))
                    self.assertEqual({stream['codec_name'] for stream in meta['streams']}, expected_codecs)
                    self.assertAlmostEqual(float(meta['format']['duration']), 12, delta=0.1)
                    output.unlink()
                    task_dir = self.manager.directory(UUID(task_id))
                    self.assertEqual([path.name for path in task_dir.iterdir()], [f'archivo.{fmt}'])

            first = self.start(AUDIO_URL, 'm4a')
            second = self.start(FIXTURE_URL, 'mp4')
            self.assertNotEqual(first, second)
            self.assertEqual(self.wait_for_result(first)['filename'], 'Muestra sintética.m4a')
            self.assertEqual(self.wait_for_result(second)['filename'], 'Muestra sintética.mp4')

    def test_missing_output_and_server_errors(self):
        with patch('app.missing_tools', return_value=['ffmpeg']):
            self.assertEqual(self.client.get('/api/health').status_code, 503)
            self.assertEqual(self.client.post('/api/start-download', json={'url': FIXTURE_URL, 'format': 'mp3'}).status_code, 503)
        with patch('tasks.download_media', return_value='fake.mp3'):
            task_id = self.start()
            self.assertEqual(self.wait_for_result(task_id)['error'], 'No se generó el archivo solicitado.')
            self.assertEqual(self.client.get(f'/api/download/{task_id}').status_code, 404)
            self.assertFalse(self.manager.directory(UUID(task_id)).exists())
        with patch('tasks.download_media', side_effect=RuntimeError('private server detail')):
            task_id = self.start()
            self.assertEqual(self.wait_for_result(task_id)['error'],
                             'Ocurrió un error al procesar el archivo. Inténtalo de nuevo más tarde.')
        with synthetic_youtube():
            self.assertIn('restringió', self.wait_for_result(self.start(ERROR_URL))['error'])

    def test_concurrent_tasks_and_queue_limit(self):
        release = Event()
        running = Barrier(3)

        def held_download(_url, fmt, directory, update, _logger, *, max_video_height):
            update('descargando', 40)
            running.wait(timeout=5)
            if not release.wait(5):
                raise RuntimeError('No se liberaron las tareas de prueba.')
            (directory / f'archivo.{fmt}').write_bytes(b'synthetic')
            return f'synthetic.{fmt}'

        self.manager.max_pending = 2
        with patch('tasks.download_media', side_effect=held_download):
            def submit(fmt):
                # Each HTTP client has its own request context.
                response = self.app.test_client().post('/api/start-download', json={'url': FIXTURE_URL, 'format': fmt})
                self.assertEqual(response.status_code, 202)
                return response.json['task_id']

            with ThreadPoolExecutor(max_workers=2) as executor:
                first, second = executor.map(submit, ('mp3', 'mp4'))
            try:
                running.wait(timeout=5)
                self.assertNotEqual(first, second)
                for task_id in (first, second):
                    self.assertEqual(self.client.get(f'/api/status/{task_id}').json['progress'], 40)
                    self.assertEqual(self.client.get(f'/api/download/{task_id}').status_code, 404)
                rejected = self.client.post('/api/start-download', json={'url': FIXTURE_URL, 'format': 'm4a'})
                self.assertEqual(rejected.status_code, 429)
                self.assertEqual(rejected.headers['Retry-After'], '30')
            finally:
                release.set()
            for task_id in (first, second):
                self.assertEqual(self.wait_for_result(task_id)['status'], 'completado')

    def test_cleanup_waits_for_open_download_and_removes_orphans(self):
        self.manager.ttl = 0.8
        orphan = self.manager.directory(uuid4())
        orphan.mkdir()
        os.utime(orphan, (time() - 60, time() - 60))

        def successful_download(_url, fmt, directory, _update, _logger, *, max_video_height):
            (directory / f'archivo.{fmt}').write_bytes(b'synthetic')
            return f'synthetic.{fmt}'

        with patch('tasks.download_media', side_effect=successful_download):
            task_id = self.start()
            self.assertEqual(self.wait_for_result(task_id)['status'], 'completado')
        directory = self.manager.directory(UUID(task_id))
        with self.client.get(f'/api/download/{task_id}', buffered=False) as response:
            self.assertEqual(response.status_code, 200)
            sleep(1)
            self.assertTrue(directory.exists())
            self.assertFalse(orphan.exists())
            self.assertEqual(self.client.get(f'/api/status/{task_id}').status_code, 404)
        deadline = monotonic() + 3
        while directory.exists() and monotonic() < deadline:
            sleep(0.05)
        self.assertFalse(directory.exists())

    def test_environment_limits(self):
        values = {
            'DOWNLOAD_WORKERS': '1',
            'MAX_PENDING_TASKS': '2',
            'MAX_TRACKED_TASKS': '3',
            'DOWNLOAD_TTL_SECONDS': '75',
            'MAX_VIDEO_HEIGHT': '144',
        }
        with patch.dict(os.environ, values):
            app = create_app({'DOWNLOAD_DIR': self.folder})
            manager = app.extensions['download_tasks']
            try:
                self.assertEqual((manager.max_pending, manager.max_tracked, manager.ttl, manager.max_video_height),
                                 (2, 3, 75, 144))
            finally:
                manager.close()
        for override, message in (
            ({'MAX_VIDEO_HEIGHT': '2160'}, 'MAX_VIDEO_HEIGHT'),
            ({'DOWNLOAD_TTL_SECONDS': 'mucho'}, 'DOWNLOAD_TTL_SECONDS'),
            ({'DOWNLOAD_WORKERS': '3'}, 'DOWNLOAD_WORKERS <= MAX_PENDING_TASKS'),
        ):
            with self.subTest(override=override), patch.dict(os.environ, {**values, **override}):
                with self.assertRaisesRegex(ValueError, message):
                    create_app({'DOWNLOAD_DIR': self.folder})

    def test_mp4_height_cap_applies_to_h264_sources(self):
        self.manager.max_video_height = 144
        with synthetic_youtube():
            task_id = self.start(MERGE_URL, 'mp4')
            self.assertEqual(self.wait_for_result(task_id)['status'], 'completado')
            output = self.manager.directory(UUID(task_id)) / 'archivo.mp4'
            height = subprocess.check_output([
                'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=height',
                '-of', 'default=nw=1:nk=1', str(output),
            ])
            self.assertEqual(int(height), 144)


if __name__ == '__main__':
    unittest.main()
