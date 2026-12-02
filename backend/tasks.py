from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from shutil import disk_usage, rmtree
from threading import Event, Lock, Thread
from time import monotonic, time
from uuid import UUID, uuid4

from yt_dlp.utils import DownloadError

from media import FORMATS, MAX_SOURCE_BYTES, MediaError, download_media, youtube_error_message


TERMINAL = {'completado', 'error'}
TASK_PREFIX = 'task-'


@dataclass
class Task:
    format_type: str
    status: str = 'pendiente'
    progress: int = 0
    filename: str | None = None
    error: str | None = None
    expires_at: float | None = None
    readers: int = 0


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
        self.tasks: dict[UUID, Task] = {}
        self.lock = Lock()
        self.closed = Event()
        self.executor = ThreadPoolExecutor(max_workers=config['DOWNLOAD_WORKERS'], thread_name_prefix='download')
        self.cleaner = Thread(target=self.cleanup_periodically, name='download-cleanup', daemon=True)
        self.cleaner.start()

    def directory(self, task_id):
        return self.folder / f'{TASK_PREFIX}{task_id}'

    def submit(self, url, format_type):
        with self.lock:
            active = sum(task.status not in TERMINAL for task in self.tasks.values())
            if active >= self.max_pending or len(self.tasks) >= self.max_tracked:
                return None
            task_id = uuid4()
            self.tasks[task_id] = Task(format_type)
            try:
                self.executor.submit(self.run, task_id, url, format_type)
            except RuntimeError:
                del self.tasks[task_id]
                self.logger.exception('No se pudo programar la tarea %s', task_id)
                return None
        return task_id

    def status(self, task_id):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or self.expired(task):
                return None
            result = {'status': task.status, 'progress': task.progress}
            if task.filename:
                result['filename'] = task.filename
            if task.error:
                result['error'] = task.error
            return result

    def open_download(self, task_id):
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or task.status != 'completado' or self.expired(task):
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

    def update_progress(self, task_id, status, progress):
        with self.lock:
            task = self.tasks[task_id]
            task.status = status
            task.progress = max(task.progress, min(99, progress))

    def run(self, task_id, url, format_type):
        self.update_progress(task_id, 'iniciando', 0)
        directory = self.directory(task_id)
        filename = None
        error = None
        try:
            if disk_usage(self.folder).free < self.min_free_bytes:
                raise MediaError('El servidor tiene poco espacio disponible. Inténtalo más tarde.')
            directory.mkdir()
            filename = download_media(
                url, format_type, directory,
                lambda status, progress: self.update_progress(task_id, status, progress),
                self.logger,
                max_video_height=self.max_video_height,
            )
            final_file = directory / f'archivo.{format_type}'
            if not final_file.is_file() or final_file.stat().st_size == 0:
                raise MediaError('No se generó el archivo solicitado.')
        except MediaError as exc:
            self.logger.warning('Tarea %s: %s', task_id, exc)
            error = str(exc)
        except DownloadError as exc:
            self.logger.warning('yt-dlp falló en la tarea %s: %s', task_id, exc)
            error = youtube_error_message(exc)
        except Exception:
            self.logger.exception('Error inesperado en la tarea %s', task_id)
            error = 'Ocurrió un error al procesar el archivo. Inténtalo de nuevo más tarde.'

        if error:
            self.remove_directory(directory)
        with self.lock:
            task = self.tasks[task_id]
            task.status = 'error' if error else 'completado'
            task.error = error
            task.expires_at = monotonic() + self.ttl
            if not error:
                task.filename = filename
                task.progress = 100

    @staticmethod
    def expired(task):
        return task.expires_at is not None and monotonic() >= task.expires_at

    def remove_directory(self, directory):
        try:
            rmtree(directory)
        except FileNotFoundError:
            pass
        except OSError:
            self.logger.exception('No se pudo limpiar %s', directory.name)
            return False
        return True

    def cleanup(self):
        with self.lock:
            expired_ids = [
                task_id for task_id, task in self.tasks.items()
                if self.expired(task) and not task.readers
            ]
        for task_id in expired_ids:
            if self.remove_directory(self.directory(task_id)):
                with self.lock:
                    del self.tasks[task_id]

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
