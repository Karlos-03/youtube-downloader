import os
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from shutil import disk_usage, rmtree
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from uuid import UUID, uuid4

from media import FORMATS, MAX_SOURCE_BYTES, MediaError, YouTubeRateLimit, download_media
from worker import INTERNAL_ERROR, MediaWorker, execute_download


TERMINAL = {'completado', 'error', 'cancelado'}
TASK_PREFIX = 'task-'


@dataclass
class Task:
    format_type: str
    owner: str | None = None
    status: str = 'pendiente'
    progress: int = 0
    filename: str | None = None
    error: str | None = None
    expires_at: float | None = None
    readers: int = 0
    transfer: dict | None = None
    future: Future | None = None
    worker: MediaWorker | None = None


class DownloadTasks:
    def __init__(self, config, logger):
        self.folder = Path(config['DOWNLOAD_DIR']).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.logger = logger
        self.max_pending = config['MAX_PENDING_TASKS']
        self.max_tracked = config['MAX_TRACKED_TASKS']
        self.max_video_height = config['MAX_VIDEO_HEIGHT']
        self.min_free_bytes = 2 * MAX_SOURCE_BYTES * config['DOWNLOAD_WORKERS']
        self.ttl = config['DOWNLOAD_TTL_SECONDS']
        self.interval = config['CLEANUP_INTERVAL_SECONDS']
        self.inline_tests = config['TESTING'] and config.get('DOWNLOAD_INLINE_TESTS', False)
        self.worker_command = [sys.executable, '-m', 'worker']
        self.tasks: dict[UUID, Task] = {}
        self.lock = Lock()
        self.youtube_retry_at = 0
        self.closed = Event()
        self.executor = ThreadPoolExecutor(max_workers=config['DOWNLOAD_WORKERS'], thread_name_prefix='download')
        self.cleaner = Thread(target=self.cleanup_periodically, name='download-cleanup', daemon=True)
        self.cleaner.start()

    def directory(self, task_id):
        return self.folder / f'{TASK_PREFIX}{task_id}'

    def check_youtube(self):
        with self.lock:
            remaining = ceil(self.youtube_retry_at - monotonic())
        if remaining > 0:
            raise YouTubeRateLimit(remaining)

    @contextmanager
    def youtube_request(self):
        self.check_youtube()
        try:
            yield
        except YouTubeRateLimit as exc:
            with self.lock:
                self.youtube_retry_at = max(self.youtube_retry_at, monotonic() + exc.retry_after)
            self.logger.warning('YouTube respondió con HTTP 429. Pausa de %s s aplicada.', exc.retry_after)
            raise

    def submit(self, url, format_type, quality=None, *, owner=None):
        with self.lock:
            active = sum(task.status not in TERMINAL for task in self.tasks.values())
            if active >= self.max_pending:
                return None
            if len(self.tasks) >= self.max_tracked:
                cancelled = next((key for key, task in self.tasks.items() if task.status == 'cancelado'), None)
                if cancelled is None:
                    return None
                del self.tasks[cancelled]
            task_id = uuid4()
            task = self.tasks[task_id] = Task(format_type, owner=owner)
            try:
                task.future = self.executor.submit(self.run, task_id, url, format_type, quality)
            except RuntimeError:
                del self.tasks[task_id]
                self.logger.exception('No se pudo programar la tarea %s', task_id)
                return None
        return task_id

    def status(self, task_id, *, owner=None):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or task.owner != owner or self.expired(task):
                return None
            result = {'status': task.status, 'progress': task.progress}
            if task.transfer:
                result['transfer'] = task.transfer
            if task.filename:
                result['filename'] = task.filename
            if task.error:
                result['error'] = task.error
            return result

    def cancel(self, task_id, *, owner=None):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or task.owner != owner or self.expired(task):
                return None
            if task.status not in TERMINAL and task.status != 'cancelando':
                task.transfer = None
                if task.future.cancel():
                    self.finish_cancellation(task)
                else:
                    task.status = 'cancelando'
                    if task.worker:
                        task.worker.stop()
            return task.status

    def finish_cancellation(self, task):
        task.status = 'cancelado'
        task.expires_at = monotonic() + self.ttl

    def open_download(self, task_id, *, owner=None):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or task.owner != owner or task.status != 'completado' or self.expired(task):
                return None
            path = self.directory(task_id) / f'archivo.{task.format_type}'
            if not path.is_file():
                task.status = 'error'
                task.error = 'El archivo ya no está disponible. Inicia otra descarga.'
                task.filename = None
                return None
            task.readers += 1
            return path, task.filename, FORMATS[task.format_type]

    def release_download(self, task_id):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is not None:
                task.readers -= 1

    def update_progress(self, task_id, status, progress, transfer=None):
        with self.lock:
            task = self.tasks[task_id]
            if task.status == 'cancelando':
                return
            task.status = status
            task.progress = max(task.progress, min(99, progress))
            task.transfer = transfer

    def run(self, task_id, url, format_type, quality):
        directory = self.directory(task_id)
        worker = None
        filename = None
        error = None
        try:
            with self.lock:
                task = self.tasks[task_id]
                if task.status == 'cancelando':
                    self.finish_cancellation(task)
                    return
                task.status = 'iniciando'
            if disk_usage(self.folder).free < self.min_free_bytes:
                raise MediaError('El servidor tiene poco espacio disponible. Inténtalo más tarde.')
            directory.mkdir()
            payload = dict(task_id=str(task_id), url=url, format=format_type, directory=str(directory),
                           max_video_height=self.max_video_height, quality=quality)

            def update(status, progress, transfer=None):
                self.update_progress(task_id, status, progress, transfer)

            with self.youtube_request():
                if self.inline_tests:
                    filename = execute_download(payload, update, self.logger, download_media)
                else:
                    worker = MediaWorker(self.worker_command)
                    with self.lock:
                        cancelled = task.status == 'cancelando'
                        if not cancelled:
                            task.worker = worker
                    if not cancelled:
                        filename = worker.run(payload, update)
            final_file = directory / f'archivo.{format_type}'
            if filename is None or not final_file.is_file() or final_file.stat().st_size == 0:
                raise MediaError('No se generó el archivo solicitado.')
        except MediaError as exc:
            if task.status != 'cancelando':
                self.logger.warning('Tarea %s: %s', task_id, exc)
            error = str(exc)
        except Exception:
            if task.status != 'cancelando':
                self.logger.exception('Error inesperado en la tarea %s', task_id)
            error = INTERNAL_ERROR
        finally:
            if worker:
                with self.lock:
                    if os.name == 'nt' or worker.process.poll() is None:
                        worker.stop()
                    task.worker = None
                worker.process.wait()
                worker.process.stdout.close()

        with self.lock:
            if task.status != 'cancelando' and not error:
                task.status = 'completado'
                task.filename = filename
                task.progress = 100
                task.transfer = None
                task.expires_at = monotonic() + self.ttl
                return

        self.remove_directory(directory, retry=True)
        with self.lock:
            if task.status == 'cancelando':
                self.finish_cancellation(task)
            else:
                task.status = 'error'
                task.error = error
                task.transfer = None
                task.expires_at = monotonic() + self.ttl

    @staticmethod
    def expired(task):
        return task.expires_at is not None and monotonic() >= task.expires_at

    def remove_directory(self, directory, retry=False):
        attempts = 10 if retry else 1
        for attempt in range(attempts):
            try:
                rmtree(directory)
                return True
            except FileNotFoundError:
                return True
            except OSError:
                if not directory.exists():
                    return True
                if attempt == attempts - 1:
                    self.logger.exception('No se pudo limpiar %s', directory.name)
                    return False
                sleep(0.1)

    def cleanup(self):
        with self.lock:
            expired_ids = [
                task_id for task_id, task in self.tasks.items()
                if self.expired(task) and not task.readers
            ]
        for task_id in expired_ids:
            if self.remove_directory(self.directory(task_id)):
                with self.lock:
                    self.tasks.pop(task_id, None)

        oldest_allowed = time() - self.ttl
        for directory in self.folder.glob(f'{TASK_PREFIX}*'):
            try:
                task_id = UUID(directory.name.removeprefix(TASK_PREFIX))
                with self.lock:
                    known = task_id in self.tasks
                if not known and directory.stat().st_mtime <= oldest_allowed:
                    self.remove_directory(directory)
            except (ValueError, FileNotFoundError):
                continue

    def cleanup_periodically(self):
        while not self.closed.is_set():
            try:
                self.cleanup()
            except OSError:
                self.logger.exception('Error al revisar los archivos temporales')
            self.closed.wait(self.interval)

    def close(self):
        self.closed.set()
        self.cleaner.join()
        self.executor.shutdown(wait=True)
