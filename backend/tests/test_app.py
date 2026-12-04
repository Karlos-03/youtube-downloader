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

from yt_dlp import YoutubeDL

from app import create_app, youtube_video_url
from media import choose_video_formats
from tests.fixture_server import AUDIO_URL, ERROR_URL, FIXTURE_URL, MERGE_URL, QUALITY_URL, synthetic_youtube


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app({
            'TESTING': True,
            'DOWNLOAD_INLINE_TESTS': True,
            'DOWNLOAD_DIR': self.folder,
            'CORS_ORIGINS': 'http://localhost:5173',
            'DOWNLOAD_TTL_SECONDS': 5,
            'CLEANUP_INTERVAL_SECONDS': 0.1,
            'YOUTUBE_DATA_API_KEY': '',
        })
        self.manager = self.app.extensions['download_tasks']
        self.addCleanup(self.manager.close)
        self.client = self.app.test_client()

    def start(self, url=FIXTURE_URL, format_type='mp3', quality=None):
        data = {'url': url, 'format': format_type, 'download_permission_confirmed': True}
        if quality is not None:
            data['quality'] = quality
        response = self.client.post('/api/start-download', json=data)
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

    def test_public_preview_reuses_canonical_id_and_only_uses_oembed(self):
        self.app.config['MAX_VIDEO_HEIGHT'] = 720
        with patch('preview.get_json', return_value={
            'title': 'Título público', 'author_name': 'Canal público', 'thumbnail_url': 'https://example.org/img.jpg',
        }) as oembed, patch('preview.inspect_youtube') as extractor:
            aliases = (FIXTURE_URL, 'https://youtu.be/fixture0001?t=12')
            results = [self.client.get('/api/preview', query_string={'url': url}) for url in aliases]
            self.assertEqual([response.status_code for response in results], [200, 200])
            self.assertEqual(results[0].json, results[1].json)
            preview = results[0].json
            self.assertEqual((preview['title'], preview['channel']), ('Título público', 'Canal público'))
            self.assertIsNone(preview['thumbnail_url'])
            self.assertIsNone(preview['duration_seconds'])
            self.assertEqual([option['value'] for option in preview['qualities']['mp4']], [None, 360, 480, 720])
            self.assertTrue(all(not option['verified'] and option['estimated_bytes'] is None
                                for option in preview['qualities']['mp4'][1:]))
            self.assertEqual([option['value'] for option in preview['qualities']['m4a']], [None, 128, 192, 256])
            self.assertTrue(all(option['estimated_bytes'] is None for option in preview['qualities']['m4a']))
            self.assertIsNone(preview['qualities']['mp3'][0]['estimated_bytes'])
            oembed.assert_called_once_with('https://www.youtube.com/oembed', {'url': FIXTURE_URL, 'format': 'json'})
            extractor.assert_not_called()
            self.assertEqual(self.manager.tasks, {})
        self.assertEqual(self.client.get('/api/preview', query_string={'url': 'https://example.org'}).status_code, 400)

    def test_data_api_preview_supplies_duration_and_mp3_estimates(self):
        self.app.config['YOUTUBE_DATA_API_KEY'] = 'clave-de-prueba'
        with patch('preview.requests.get') as get:
            get.return_value.status_code = 200
            get.return_value.json.return_value = {'items': [{
                'snippet': {'title': 'Título', 'channelTitle': 'Canal', 'thumbnails': {
                    'high': {'url': 'https://i.ytimg.com/vi/fixture0001/hqdefault.jpg'},
                }}, 'contentDetails': {'duration': 'PT1M30S'},
            }]}
            result = self.client.get('/api/preview', query_string={'url': FIXTURE_URL})
            self.assertEqual(result.status_code, 200, result.get_json())
            self.assertEqual(result.json['duration_seconds'], 90)
            self.assertEqual({option['value']: option['estimated_bytes'] for option in result.json['qualities']['mp3']},
                             {128: 1440000, 192: 2160000, 256: 2880000, 320: 3600000})
            self.assertEqual(get.call_args.kwargs['headers'], {'X-Goog-Api-Key': 'clave-de-prueba'})

    def test_data_api_failure_keeps_public_preview_and_unknown_duration(self):
        self.app.config['YOUTUBE_DATA_API_KEY'] = 'clave-de-prueba'
        with patch('preview.requests.get') as get:
            first, second = get.return_value, type(get.return_value)()
            first.status_code, second.status_code = 403, 200
            second.json.return_value = {'title': 'Ficha básica', 'author_name': 'Canal'}
            get.side_effect = [first, second]
            result = self.client.get('/api/preview', query_string={'url': FIXTURE_URL})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['title'], 'Ficha básica')
            self.assertIsNone(result.json['duration_seconds'])
            self.assertIn('Se muestra la ficha básica', result.json['notice'])
            self.assertNotIn('clave-de-prueba', result.get_data(as_text=True))
            self.assertEqual(get.call_args.args[0], 'https://www.youtube.com/oembed')
            self.assertIsNone(get.call_args.kwargs['headers'])

    def test_authorized_preview_can_complete_missing_duration_with_data_api(self):
        self.app.config['YOUTUBE_DATA_API_KEY'] = 'clave-de-prueba'
        with YoutubeDL({'quiet': True}) as downloader, patch(
            'preview.inspect_youtube', return_value=(downloader, {'title': 'Ficha autorizada'})
        ), patch('preview.data_api_metadata', return_value=('Otro título', None, None, 75)) as api:
            result = self.client.post('/api/preview', json={'url': QUALITY_URL, 'download_permission_confirmed': True})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['title'], 'Ficha autorizada')
            self.assertEqual(result.json['duration_seconds'], 75)
            self.assertEqual(result.json['qualities']['mp3'][-1]['estimated_bytes'], 1200000)
            api.assert_called_once_with('fixture0005', 'clave-de-prueba')

    def test_preview_failure_still_reports_profiles_with_server_limit(self):
        self.app.config['MAX_VIDEO_HEIGHT'] = 480
        with patch('preview.requests.get') as get:
            get.return_value.status_code = 403
            response = self.client.get('/api/preview', query_string={'url': FIXTURE_URL})
            self.assertEqual(response.status_code, 404)
            self.assertEqual([option['value'] for option in response.json['qualities']['mp4']], [None, 360, 480])
            self.assertTrue(all(option['estimated_bytes'] is None for option in response.json['qualities']['mp4']))

    def test_quality_validation_and_processing(self):
        self.app.config['MAX_VIDEO_HEIGHT'] = 720
        for format_type, quality in (('mp3', True), ('mp3', 96), ('m4a', 320), ('mp4', '360'), ('mp4', 1080)):
            with self.subTest(format_type=format_type, quality=quality):
                response = self.client.post('/api/start-download', json={
                    'url': QUALITY_URL, 'format': format_type, 'quality': quality,
                })
                self.assertEqual(response.status_code, 400)
        self.app.config['MAX_VIDEO_HEIGHT'] = 144
        with synthetic_youtube(with_quality_sample=True):
            limited = self.client.post('/api/preview', json={'url': QUALITY_URL, 'download_permission_confirmed': True})
            self.assertEqual(limited.status_code, 200, limited.get_json())
            self.assertEqual([option['value'] for option in limited.json['qualities']['mp4']], [None])

        # Use a fresh cache and the default limits for the allowed source.
        self.app = create_app({'TESTING': True, 'DOWNLOAD_INLINE_TESTS': True, 'DOWNLOAD_DIR': self.folder / 'qualities'})
        self.manager = self.app.extensions['download_tasks']
        self.addCleanup(self.manager.close)
        self.client = self.app.test_client()
        with synthetic_youtube(with_quality_sample=True):
            result = self.client.post('/api/preview', json={'url': QUALITY_URL, 'download_permission_confirmed': True})
            self.assertEqual(result.status_code, 200, result.get_json())
            preview = result.json
            self.assertEqual((preview['title'], preview['channel'], preview['duration_seconds']),
                             ('Muestra con calidades', 'Canal de prueba', 4))
            self.assertTrue(preview['formats_verified'])
            video = {option['value']: option for option in preview['qualities']['mp4']}
            self.assertEqual(list(video), [None, 360, 480, 720, 1080])
            self.assertTrue(video[360]['verified'])
            self.assertFalse(video[480]['verified'])
            self.assertGreater(video[360]['estimated_bytes'], 0)
            self.assertEqual(video[360]['estimated_bytes'], video[480]['estimated_bytes'])
            audio = {option['value']: option['estimated_bytes'] for option in preview['qualities']['m4a']}
            self.assertEqual(list(audio), [None, 128, 192, 256])
            self.assertEqual(audio[None], audio[256])
            self.assertLess(audio[128], audio[256])
            self.assertFalse(list(self.manager.folder.iterdir()))
            for fmt, quality in (('mp4', 360), ('mp4', 480), ('mp3', 128), ('m4a', 128), ('m4a', 256)):
                with self.subTest(fmt=fmt):
                    task_id = self.start(QUALITY_URL, fmt, quality)
                    result = self.wait_for_result(task_id)
                    self.assertEqual(result['status'], 'completado', result)
                    output = self.manager.directory(UUID(task_id)) / f'archivo.{fmt}'
                    tracks = json.loads(subprocess.check_output([
                        'ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output),
                    ]))['streams']
                    if fmt == 'mp4':
                        self.assertEqual(next(track['height'] for track in tracks if track['codec_type'] == 'video'), 360)
                    elif fmt == 'mp3':
                        self.assertEqual(int(tracks[0]['bit_rate']), 128000)
                    else:
                        self.assertEqual(tracks[0]['codec_name'], 'aac')
                        self.assertLess(int(tracks[0]['bit_rate']), 145000 if quality == 128 else 215000)
            missing = self.wait_for_result(self.start(AUDIO_URL, 'mp4', 480))
            self.assertEqual(missing['status'], 'error')
            self.assertIn('480p', missing['error'])

    def test_automatic_resolution_retains_audio(self):
        info = {
            'formats': [
                {'format_id': 'combined', 'height': 360, 'vcodec': 'avc1', 'acodec': 'mp4a', 'ext': 'mp4'},
                {'format_id': 'silent', 'height': 720, 'vcodec': 'avc1', 'acodec': 'none', 'ext': 'mp4'},
            ],
            'has_merged_format': True,
            'incomplete_formats': False,
        }
        with YoutubeDL({'quiet': True}) as downloader:
            best, = choose_video_formats(downloader, info, 1080)
            self.assertEqual(best['format_id'], 'combined')
            lower, = choose_video_formats(downloader, info, 1080, 720)
            self.assertEqual(lower['format_id'], 'combined')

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
            self.assertEqual(self.client.post('/api/start-download', json={
                'url': FIXTURE_URL, 'format': 'mp3', 'download_permission_confirmed': True,
            }).status_code, 503)
        with patch('tasks.download_media', return_value='fake.mp3'):
            task_id = self.start()
            self.assertEqual(self.wait_for_result(task_id)['error'], 'No se generó el archivo solicitado.')
            self.assertEqual(self.client.get(f'/api/download/{task_id}').status_code, 404)
            self.assertFalse(self.manager.directory(UUID(task_id)).exists())
        with patch('tasks.download_media', side_effect=RuntimeError('private server detail')):
            task_id = self.start()
            self.assertEqual(self.wait_for_result(task_id)['error'],
                             'Ocurrió un error interno al procesar el archivo. Inténtalo de nuevo más tarde.')
        with synthetic_youtube():
            self.assertIn('restringió', self.wait_for_result(self.start(ERROR_URL))['error'])

    def test_concurrent_tasks_and_queue_limit(self):
        release = Event()
        running = Barrier(3)

        def held_download(_url, fmt, directory, update, _logger, *, max_video_height, quality):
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
                response = self.app.test_client().post('/api/start-download', json={
                    'url': FIXTURE_URL, 'format': fmt, 'download_permission_confirmed': True,
                })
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
                rejected = self.client.post('/api/start-download', json={
                    'url': FIXTURE_URL, 'format': 'm4a', 'download_permission_confirmed': True,
                })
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

        def successful_download(_url, fmt, directory, _update, _logger, *, max_video_height, quality):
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
