import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch

from app import create_app
from worker import main


def fixture_download(url, format_type, directory, update, logger, **options):
    directory = Path(directory)
    if format_type == 'mp3':
        connection = HTTPConnection('127.0.0.1', int(os.environ['TEST_TRANSFER_PORT']), timeout=25)
        started = monotonic()
        connection.request('GET', '/sample')
        response = connection.getresponse()
        with (directory / 'archivo.part').open('wb') as partial:
            partial.write(response.read(4096))
            partial.flush()
            update('descargando', 40, {
                'downloaded_bytes': 4096, 'total_bytes': int(response.getheader('Content-Length')),
                'speed_bps': 4096 / (monotonic() - started),
            })
            response.read()
    if format_type == 'm4a':
        child = subprocess.Popen([
            'ffmpeg', '-v', 'error', '-nostdin', '-re', '-f', 'lavfi', '-i',
            'sine=frequency=440', '-t', '120', '-y', str(directory / 'partial.wav'),
        ])
        (directory / 'ffmpeg.pid').write_text(str(child.pid))
        update('procesando', 95)
        child.wait()
    (directory / f'archivo.{format_type}').write_bytes(b'fixture')
    return f'fixture.{format_type}'


@skipUnless(os.name == 'nt', 'Comprueba el objeto de trabajo de Windows')
class CancelTest(TestCase):
    def test_transfer_conversion_and_completed_task(self):
        release = Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', '8192')
                self.end_headers()
                self.wfile.write(b'a' * 4096)
                release.wait(20)

            def log_message(self, *args):
                pass

        with TemporaryDirectory() as folder:
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            self.addCleanup(server.server_close)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            self.addCleanup(release.set)
            with patch.dict(os.environ, TEST_TRANSFER_PORT=str(server.server_port)):
                app = create_app({
                    'TESTING': True, 'DOWNLOAD_DIR': folder, 'DOWNLOAD_WORKERS': 1,
                    'MAX_PENDING_TASKS': 1, 'MAX_TRACKED_TASKS': 2,
                })
                tasks = app.extensions['download_tasks']
                tasks.worker_command = [sys.executable, '-m', 'tests.test_cancel']
                client = app.test_client()

                def start(format_type):
                    response = client.post('/api/start-download', json={
                        'url': 'https://youtu.be/fixture0001', 'format': format_type,
                        'download_permission_confirmed': True,
                    })
                    self.assertIn(response.status_code, (200, 202), response.get_json())
                    return response.get_json()['task_id']

                def await_status(task_id, status):
                    deadline = monotonic() + 15
                    while monotonic() < deadline:
                        result = client.get(f'/api/status/{task_id}').get_json()
                        if result['status'] == status:
                            return result
                        self.assertNotEqual(result['status'], 'error', result)
                        sleep(0.05)
                    self.fail(f'Se esperaba {status}: {result}')

                def cancel(task_id):
                    self.assertIn(client.post(f'/api/cancel/{task_id}').status_code, (200, 202))
                    result = await_status(task_id, 'cancelado')
                    self.assertNotIn('transfer', result)
                    self.assertFalse((Path(folder) / f'task-{task_id}').exists())

                try:
                    transfer_id = start('mp3')
                    transfer = await_status(transfer_id, 'descargando')['transfer']
                    self.assertEqual(transfer['downloaded_bytes'], 4096)
                    self.assertEqual(transfer['total_bytes'], 8192)
                    self.assertGreater(transfer['speed_bps'], 0)
                    cancel(transfer_id)

                    conversion_id = start('m4a')
                    await_status(conversion_id, 'procesando')
                    pid = int((Path(folder) / f'task-{conversion_id}' / 'ffmpeg.pid').read_text())
                    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                    kernel.OpenProcess.restype = wintypes.HANDLE
                    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
                    handle = kernel.OpenProcess(0x100000, False, pid)
                    self.assertTrue(handle)
                    try:
                        self.assertEqual(kernel.WaitForSingleObject(handle, 0), 258)
                        cancel(conversion_id)
                        self.assertEqual(kernel.WaitForSingleObject(handle, 1000), 0)
                    finally:
                        kernel.CloseHandle(handle)

                    completed_id = start('mp4')
                    await_status(completed_id, 'completado')
                    self.assertEqual(client.post(f'/api/cancel/{completed_id}').get_json()['status'], 'completado')
                    self.assertTrue((Path(folder) / f'task-{completed_id}' / 'archivo.mp4').is_file())
                finally:
                    release.set()
                    if 'conversion_id' in locals():
                        client.post(f'/api/cancel/{conversion_id}')
                    if 'transfer_id' in locals():
                        client.post(f'/api/cancel/{transfer_id}')
                    tasks.close()


if __name__ == '__main__':
    main(fixture_download)
