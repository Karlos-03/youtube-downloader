import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from yt_dlp import YoutubeDL
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import HTTPError

from app import create_app
from media import YouTubeDownloader, YouTubeRateLimit, youtube_error_message
from worker import main


URL = 'https://www.youtube.com/watch?v=fixture0001'


def limited_download(*args, **kwargs):
    raise YouTubeRateLimit(115)


class RateLimitTest(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app({'TESTING': True, 'DOWNLOAD_DIR': folder, 'YOUTUBE_DATA_API_KEY': ''})
        self.tasks = self.app.extensions['download_tasks']
        self.addCleanup(self.tasks.close)
        self.client = self.app.test_client()

    def test_extraction_stops_at_first_429_even_for_nonfatal_request(self):
        class FixtureExtractor(InfoExtractor):
            _VALID_URL = r'https://www\.youtube\.com/watch\?v=(?P<id>fixture0001)$'

            def _real_extract(self, url):
                self._download_webpage(url, 'fixture0001', fatal=False)
                self._download_webpage(url, 'fixture0001')

        response = Response(BytesIO(b''), URL, {'Retry-After': '120'}, status=429)
        with YouTubeDownloader({'allowed_extractors': [], 'quiet': True}) as downloader, patch.object(
            YoutubeDL, 'urlopen', side_effect=HTTPError(response),
        ) as request:
            downloader.add_info_extractor(FixtureExtractor())
            with self.assertRaises(YouTubeRateLimit) as raised:
                downloader.extract_info(URL, download=False)
            self.assertEqual(raised.exception.retry_after, 120)
            request.assert_called_once()
            self.assertTrue(response.closed)
        self.assertIn('restringió el acceso', youtube_error_message("Sign in to confirm you're not a bot"))

    def test_preview_429_pauses_upstream_requests_without_extending_on_retries(self):
        preview = '/api/preview'
        start = '/api/start-download'
        data = {'url': URL, 'format': 'mp3', 'download_permission_confirmed': True}
        with patch('preview.requests.get') as get, patch('app.missing_tools', return_value=[]):
            get.return_value.status_code = 429
            get.return_value.headers = {'Retry-After': '90'}
            first = self.client.get(preview, query_string={'url': URL})
            self.assertEqual(first.status_code, 429)
            self.assertEqual(first.headers['Retry-After'], '90')
            expiry = self.tasks.youtube_retry_at
            self.assertEqual(self.client.post(preview, json=data).status_code, 429)
            self.assertEqual(self.client.post(start, json=data).status_code, 429)
            self.assertEqual(self.tasks.youtube_retry_at, expiry)
            get.assert_called_once()
            self.assertEqual(self.tasks.tasks, {})
            with patch('tasks.monotonic', return_value=expiry + 1):
                self.tasks.check_youtube()

    def test_worker_429_pauses_later_downloads_and_preserves_status(self):
        self.tasks.worker_command = [sys.executable, '-m', 'tests.test_rate_limit']
        with patch('app.missing_tools', return_value=[]):
            data = {'url': URL, 'format': 'mp3', 'download_permission_confirmed': True}
            start = self.client.post('/api/start-download', json=data)
            self.assertEqual(start.status_code, 202)
            status_url = f"/api/status/{start.json['task_id']}"
            deadline = monotonic() + 20
            while monotonic() < deadline:
                status = self.client.get(status_url).json
                if status['status'] == 'error':
                    break
                sleep(0.01)
            self.assertEqual(status['status'], 'error')
            self.assertIn('limitó temporalmente', status['error'])
            repeat = self.client.post('/api/start-download', json=data)
            self.assertEqual(repeat.status_code, 429)
            self.assertGreaterEqual(int(repeat.headers['Retry-After']), 110)


if __name__ == '__main__':
    main(limited_download)
