"""Generate and serve synthetic media. This module is only used by tests."""

import argparse
import os
import subprocess
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from unittest.mock import patch

from yt_dlp import YoutubeDL
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError


FIXTURE_URL = 'https://www.youtube.com/watch?v=fixture0001'
MERGE_URL = 'https://www.youtube.com/watch?v=fixture0002'
ERROR_URL = 'https://www.youtube.com/watch?v=fixture0003'
AUDIO_URL = 'https://www.youtube.com/watch?v=fixture0004'
QUALITY_URL = 'https://www.youtube.com/watch?v=fixture0005'


class FixtureHandler(SimpleHTTPRequestHandler):
    def copyfile(self, source, output):
        chunk_size = max(1024, os.fstat(source.fileno()).st_size // 90)
        while chunk := source.read(chunk_size):
            output.write(chunk)
            output.flush()
            sleep(0.035)

    def log_message(self, _format, *_args):
        pass


def generate_media(folder):
    command = ['ffmpeg', '-v', 'error', '-nostdin', '-y']
    subprocess.run([
        *command, '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=20',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100', '-t', '12',
        '-c:v', 'libvpx-vp9', '-threads:v', '2', '-deadline', 'realtime',
        '-c:a', 'libopus', str(folder / 'sample.webm'),
    ], check=True)
    subprocess.run([
        *command, '-i', str(folder / 'sample.webm'),
        '-an', '-c:v', 'libx264', '-threads:v', '2', '-preset', 'ultrafast', str(folder / 'sample.mp4'),
        '-vn', '-c:a', 'aac', str(folder / 'sample.m4a'),
        '-vn', '-c:a', 'copy', str(folder / 'audio.webm'),
    ], check=True)


@contextmanager
def synthetic_youtube(with_quality_sample=False):
    with TemporaryDirectory(prefix='downloader-fixtures-') as name:
        folder = Path(name)
        generate_media(folder)
        if with_quality_sample:
            subprocess.run([
                'ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=480x360:rate=20',
                '-f', 'lavfi', '-i', 'anoisesrc=amplitude=0.2', '-t', '4',
                '-an', '-c:v', 'libx264', '-threads:v', '2', '-preset', 'ultrafast', str(folder / 'video360.mp4'),
                '-map', '1:a', '-c:a', 'aac', '-ac', '2', '-b:a', '192k', '-t', '4', str(folder / 'audio192.m4a'),
            ], check=True)
        with ThreadingHTTPServer(('127.0.0.1', 0), partial(FixtureHandler, directory=folder)) as server:
            base = f'http://127.0.0.1:{server.server_port}'
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            class FixtureExtractor(InfoExtractor):
                _VALID_URL = r'https://www\.youtube\.com/watch\?v=(?P<id>fixture000[1-5])$'
                IE_NAME = 'fixture'

                def _real_extract(self, url):
                    video_id = self._match_id(url)
                    if video_id == 'fixture0003':
                        raise ExtractorError('Sign in to confirm access', expected=True)
                    if video_id == 'fixture0005' and with_quality_sample:
                        return {
                            'id': video_id, 'title': 'Muestra con calidades', 'channel': 'Canal de prueba', 'duration': 4,
                            'thumbnail': 'https://i.ytimg.com/vi/fixture0005/hqdefault.jpg',
                            'formats': [
                                {'format_id': '360', 'url': f'{base}/video360.mp4', 'ext': 'mp4',
                                 'vcodec': 'avc1.64001e', 'acodec': 'none', 'height': 360,
                                 'filesize': (folder / 'video360.mp4').stat().st_size},
                                {'format_id': 'audio', 'url': f'{base}/audio192.m4a', 'ext': 'm4a',
                                 'vcodec': 'none', 'acodec': 'mp4a.40.2', 'abr': 192,
                                 'filesize': (folder / 'audio192.m4a').stat().st_size},
                            ],
                        }
                    if video_id == 'fixture0002':
                        formats = [
                            {'format_id': 'video', 'url': f'{base}/sample.mp4', 'ext': 'mp4',
                             'vcodec': 'avc1.64001e', 'acodec': 'none', 'height': 240},
                            {'format_id': 'audio', 'url': f'{base}/sample.m4a', 'ext': 'm4a',
                             'vcodec': 'none', 'acodec': 'mp4a.40.2'},
                        ]
                    elif video_id == 'fixture0004':
                        formats = [{
                            'format_id': 'opus', 'url': f'{base}/audio.webm', 'ext': 'webm',
                            'vcodec': 'none', 'acodec': 'opus',
                        }]
                    else:
                        formats = [{
                            'format_id': 'combined', 'url': f'{base}/sample.webm', 'ext': 'webm',
                            'vcodec': 'vp9', 'acodec': 'opus', 'height': 240,
                        }]
                    return {'id': video_id, 'title': 'Muestra sintética', 'duration': 12, 'formats': formats}

            class FixtureDownloader(YoutubeDL):
                def __init__(self, options):
                    super().__init__({**options, 'allowed_extractors': []})
                    self.add_info_extractor(FixtureExtractor())

            try:
                with patch('media.YouTubeDownloader', FixtureDownloader):
                    yield FixtureDownloader
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    from app import create_app

    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5000)
    options = parser.parse_args()
    public_preview = (('Muestra sintética', None, None, 12), None)
    with TemporaryDirectory(prefix='downloader-e2e-') as folder, synthetic_youtube(), patch(
        'preview.public_metadata', return_value=public_preview,
    ):
        app = create_app({'TESTING': True, 'DOWNLOAD_INLINE_TESTS': True, 'DOWNLOAD_DIR': folder})
        try:
            app.run(host='127.0.0.1', port=options.port)
        finally:
            app.extensions['download_tasks'].close()
