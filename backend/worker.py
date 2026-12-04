"""Run multimedia work in a process whose descendants can be stopped together."""

import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from yt_dlp.utils import DownloadError

from media import MediaError, YouTubeRateLimit, download_media, youtube_error_message


INTERNAL_ERROR = 'Ocurrió un error interno al procesar el archivo. Inténtalo de nuevo más tarde.'


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64), ('flags', wintypes.DWORD),
            ('min_working_set', ctypes.c_size_t), ('max_working_set', ctypes.c_size_t),
            ('active_processes', wintypes.DWORD), ('affinity', ctypes.c_size_t),
            ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ('basic', BasicLimits), ('io_counters', ctypes.c_uint64 * 6),
            ('memory_limits', ctypes.c_size_t * 4),
        ]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    def attach_job(pid):
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            handle = kernel.OpenProcess(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not kernel.AssignProcessToJobObject(job, handle):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                kernel.CloseHandle(handle)
        except Exception:
            kernel.CloseHandle(job)
            raise
        return job


class MediaWorker:
    def __init__(self, command):
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding='utf-8',
            cwd=Path(__file__).resolve().parent, start_new_session=os.name != 'nt',
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
        self.job = None
        if os.name == 'nt':
            try:
                # A Windows venv may start a redirector before the real Python process.
                self.job = attach_job(int(self.process.stdout.readline()))
            except (OSError, ValueError):
                self.process.stdin.close()
                self.process.wait(timeout=10)
                self.process.stdout.close()
                raise

    def stop(self):
        if os.name == 'nt':
            if self.job:
                kernel.CloseHandle(self.job)
                self.job = None
        else:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def run(self, payload, update):
        with self.process.stdin as pipe:
            pipe.write(json.dumps(payload) + '\n')
        result = None
        for line in self.process.stdout:
            message = json.loads(line)
            if 'status' in message:
                update(message['status'], message['progress'], message.get('transfer'))
            else:
                result = message
        if self.process.wait() or not result:
            raise RuntimeError('El proceso multimedia terminó sin un resultado válido.')
        if 'retry_after' in result:
            raise YouTubeRateLimit(result['retry_after'])
        if 'error' in result:
            raise MediaError(result['error'])
        return result['filename']


def execute_download(payload, update, logger, download=download_media):
    try:
        return download(
            payload['url'], payload['format'], Path(payload['directory']), update, logger,
            max_video_height=payload['max_video_height'], quality=payload['quality'],
        )
    except DownloadError as exc:
        logger.warning('yt-dlp: %s', exc)
        raise MediaError(youtube_error_message(exc)) from exc


def main(download=download_media):
    # The parent assigns the process to its job before supplying a task.
    if os.name == 'nt':
        print(os.getpid(), flush=True)
    line = sys.stdin.readline()
    if not line:
        return
    payload = json.loads(line)
    logging.basicConfig(level=logging.WARNING)
    logger = logging.getLogger(f"download.{payload['task_id']}")

    def publish(**message):
        print(json.dumps(message), flush=True)

    def update(status, progress, transfer=None):
        publish(status=status, progress=progress, transfer=transfer)

    try:
        filename = execute_download(payload, update, logger, download)
    except YouTubeRateLimit as exc:
        logger.warning('YouTube respondió HTTP 429. Pausa de %s s.', exc.retry_after)
        publish(error=str(exc), retry_after=exc.retry_after)
    except MediaError as exc:
        logger.warning('%s', exc)
        publish(error=str(exc))
    except Exception:
        logger.exception('Error inesperado en el proceso multimedia')
        publish(error=INTERNAL_ERROR)
    else:
        publish(filename=filename)


if __name__ == '__main__':
    main()
