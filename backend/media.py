import json
import os
import re
import subprocess
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from shutil import which
from time import monotonic

from yt_dlp import YoutubeDL
from yt_dlp.utils import version_tuple


FORMATS = {'mp3': 'audio/mpeg', 'm4a': 'audio/mp4', 'mp4': 'video/mp4'}
MAX_SOURCE_BYTES = 150 * 1024 * 1024
MAX_OUTPUT_BYTES = 100 * 1024 * 1024
MAX_DURATION_SECONDS = 20 * 60
TASK_SECONDS = 8 * 60


class MediaError(Exception):
    pass


@lru_cache(maxsize=1)
def missing_tools():
    missing = []
    for tool, args in (
        ('ffmpeg', ['-hide_banner', '-encoders']),
        ('ffprobe', ['-version']),
        ('node', ['--version']),
    ):
        path = which(tool)
        try:
            if not path:
                raise FileNotFoundError(tool)
            result = subprocess.check_output(
                [path, *args], stderr=subprocess.STDOUT, timeout=5, encoding='utf-8', errors='replace',
            )
        except (OSError, subprocess.SubprocessError):
            missing.append(tool)
            continue
        if tool == 'ffmpeg':
            for encoder in ('libmp3lame', 'aac', 'libx264'):
                if not re.search(rf'^\s*[AV]\S+\s+{encoder}\s', result, re.MULTILINE):
                    missing.append(f'ffmpeg:{encoder}')
        if tool == 'node' and version_tuple(result.strip().removeprefix('v')) < (22,):
            missing.append('node>=22')
    if find_spec('yt_dlp_ejs') is None:
        missing.append('yt-dlp-ejs')
    return tuple(missing)


def youtube_error_message(error):
    detail = str(error).lower()
    if any(term in detail for term in (
        'sign in', 'log in', 'private', 'age-restrict', 'not a bot', 'members-only',
        'not available in your country', 'not available in your region', 'geo-restricted',
        'http error 401', 'http error 403', 'http error 429',
    )):
        return 'YouTube restringió el acceso al video desde este servidor. Prueba con otro video autorizado.'
    if any(term in detail for term in ('unavailable', 'requested format', 'no video formats', 'http error 404')):
        return 'El video o sus formatos de descarga no están disponibles en YouTube.'
    if any(term in detail for term in ('timed out', 'connection', 'http error 5', 'name resolution')):
        return 'El servidor no pudo conectarse con YouTube. Inténtalo más tarde.'
    return 'YouTube no entregó el archivo solicitado. Prueba con otro video autorizado.'


def attachment_name(title, format_type):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', title or '').strip(' .')[:100].rstrip(' .')
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', title, re.IGNORECASE):
        title = f'_{title}'
    return f'{title or "video_descargado"}.{format_type}'


def remaining_time(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise MediaError('La tarea superó el tiempo máximo de procesamiento.')
    return seconds


def run_media_tool(args, deadline, logger):
    try:
        return subprocess.run(
            args, check=True, timeout=remaining_time(deadline),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise MediaError('La tarea superó el tiempo máximo de procesamiento.') from exc
    except subprocess.CalledProcessError as exc:
        logger.warning('%s falló con código %s: %s', args[0], exc.returncode, exc.stderr.strip())
        raise MediaError('El servidor no pudo convertir el archivo al formato solicitado.') from exc


def convert_media(source, destination, format_type, deadline, logger, max_video_height):
    tracks = json.loads(run_media_tool([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-show_entries',
        'stream=codec_type,codec_name,height', '-of', 'json', str(source),
    ], deadline, logger))['streams']
    audio = next((track['codec_name'] for track in tracks if track.get('codec_type') == 'audio'), None)
    video = next((track for track in tracks if track.get('codec_type') == 'video'), {})
    args = [
        'ffmpeg', '-v', 'error', '-nostdin', '-n', '-protocol_whitelist', 'file',
        '-threads', '2', '-filter_threads', '1', '-i', str(source), '-map_metadata', '-1', '-map_chapters', '-1',
    ]
    if format_type == 'mp3':
        args += ['-map', '0:a:0', '-c:a', 'libmp3lame', '-b:a', '320k', '-f', 'mp3']
    else:
        audio_codec = ['-c:a', 'copy'] if audio == 'aac' else ['-c:a', 'aac', '-b:a', '192k']
        if format_type == 'm4a':
            args += ['-map', '0:a:0', *audio_codec, '-f', 'ipod']
        else:
            can_copy = video.get('codec_name') == 'h264' and 0 < video.get('height', 0) <= max_video_height
            video_codec = ['-c:v', 'copy'] if can_copy else [
                '-c:v', 'libx264', '-threads:v', '2', '-preset', 'veryfast', '-crf', '20',
                '-vf', f'scale=-2:trunc(min(ih\\,{max_video_height})/2)*2', '-pix_fmt', 'yuv420p',
            ]
            args += ['-map', '0:v:0', '-map', '0:a:0?', *video_codec, *audio_codec, '-movflags', '+faststart', '-f', 'mp4']

    run_media_tool([*args, '-fs', str(MAX_OUTPUT_BYTES), str(destination)], deadline, logger)
    if not destination.is_file() or destination.stat().st_size == 0:
        raise MediaError('No se generó el archivo solicitado.')
    if destination.stat().st_size >= MAX_OUTPUT_BYTES:
        raise MediaError('El archivo supera el tamaño máximo permitido de 100 MiB.')


def download_media(url, format_type, directory, update, logger, *, max_video_height):
    deadline = monotonic() + TASK_SECONDS
    files = []
    transferred = {}

    def filter_video(info, *, incomplete):
        remaining_time(deadline)
        if info.get('is_live') or info.get('live_status') in {'is_live', 'is_upcoming', 'post_live'}:
            raise MediaError('Las emisiones en directo o programadas no están disponibles para descarga.')
        if (info.get('duration') or 0) > MAX_DURATION_SECONDS:
            raise MediaError('El video supera la duración máxima permitida de 20 minutos.')
        if not incomplete and (info.get('filesize') or info.get('filesize_approx') or 0) > MAX_SOURCE_BYTES:
            raise MediaError('El video supera el tamaño máximo de origen de 150 MiB.')

    def progress(event):
        remaining_time(deadline)
        if event['status'] not in {'downloading', 'finished'}:
            return
        current = event.get('downloaded_bytes') or 0
        total = event.get('total_bytes') or event.get('total_bytes_estimate')
        filename = event.get('filename')
        if filename:
            transferred[filename] = current
        if sum(transferred.values()) > MAX_SOURCE_BYTES:
            raise MediaError('El video supera el tamaño máximo de origen de 150 MiB.')
        # Reserve part of the bar for the second stream when yt-dlp downloads video and audio separately.
        separate_audio = event.get('info_dict', {}).get('requested_formats')
        streams = len(separate_audio) if separate_audio else len(event.get('info_dict', {}).get('requested_downloads') or [])
        streams = max(1, streams, len(transferred))
        ratio = min(1, current / total) if total else 0
        if event['status'] == 'finished':
            ratio = 1
        percent = round(90 * (max(0, len(transferred) - 1) + ratio) / streams)
        update('descargando', percent)

    # Use the path delivered after yt-dlp's internal merge and file moves.
    options = {
        'outtmpl': str(directory).replace('%', '%%') + os.sep + 'original.%(ext)s',
        'noplaylist': True,
        'allowed_extractors': ['youtube'],
        'format': 'ba[ext=m4a]/ba/b',
        'progress_hooks': [progress],
        'post_hooks': [files.append],
        'match_filter': filter_video,
        'js_runtimes': {'node': {}},
        'cachedir': False,
        'socket_timeout': 15,
        'retries': 2,
        'fragment_retries': 2,
        'skip_unavailable_fragments': False,
        'max_filesize': MAX_SOURCE_BYTES,
        'quiet': True,
        'noprogress': True,
        'nocolor': True,
        'logger': logger,
    }
    if format_type == 'mp4':
        options['format'] = (
            f'bv[height<={max_video_height}][vcodec^=avc1]+ba[ext=m4a]/b[height<={max_video_height}][ext=mp4]/'
            f'bv[height<={max_video_height}]+ba/b[height<={max_video_height}]/bv[height<={max_video_height}]/'
            'worstvideo[height<=?1080]+ba/worst[height<=?1080]/worstvideo[height<=?1080]'
        )
        options['merge_output_format'] = 'mkv'

    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
    if not info or len(files) != 1:
        raise MediaError('YouTube no entregó un archivo descargable dentro de los límites del servidor.')
    source = Path(files[0]).resolve()
    if source.parent != directory or not source.is_file() or not source.stat().st_size:
        raise MediaError('YouTube no entregó un archivo descargable dentro de los límites del servidor.')
    if source.stat().st_size > MAX_SOURCE_BYTES:
        raise MediaError('El video supera el tamaño máximo de origen de 150 MiB.')

    update('procesando', 95)
    destination = directory / f'archivo.{format_type}'
    convert_media(source, destination, format_type, deadline, logger, max_video_height)
    source.unlink()
    return attachment_name(info.get('title'), format_type)
