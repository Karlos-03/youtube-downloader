import json
import os
import re
import subprocess
from email.utils import parsedate_to_datetime
from functools import lru_cache
from importlib.util import find_spec
from math import ceil, isfinite
from pathlib import Path
from shutil import which
from time import monotonic, time

from yt_dlp import YoutubeDL
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadError, version_tuple


FORMATS = {'mp3': 'audio/mpeg', 'm4a': 'audio/mp4', 'mp4': 'video/mp4'}
MP3_BITRATES = (128, 192, 256, 320)
M4A_BITRATES = (128, 192, 256)
VIDEO_HEIGHTS = (360, 480, 720, 1080)
AUDIO_FORMAT = 'ba[ext=m4a]/ba/b'
MAX_SOURCE_BYTES = 150 * 1024 * 1024
MAX_OUTPUT_BYTES = 100 * 1024 * 1024
MAX_DURATION_SECONDS = 20 * 60
TASK_SECONDS = 8 * 60


class MediaError(Exception):
    pass


class YouTubeRateLimit(MediaError):
    def __init__(self, retry_after=60):
        super().__init__('YouTube limitó temporalmente las solicitudes. Espera antes de volver a intentarlo.')
        self.retry_after = retry_after

    @classmethod
    def from_header(cls, value):
        if value:
            try:
                seconds = int(value)
            except ValueError:
                try:
                    seconds = ceil(parsedate_to_datetime(value).timestamp() - time())
                except (ValueError, TypeError, OverflowError, OSError):
                    seconds = 0
            return cls(max(60, min(seconds, 2_147_483_647)))
        return cls()


class YouTubeDownloader(YoutubeDL):
    def urlopen(self, req):
        try:
            return super().urlopen(req)
        except HTTPError as exc:
            if exc.status != 429:
                raise
            # Stop before the extractor or file downloader can retry or fall back.
            limit = YouTubeRateLimit.from_header(exc.response.headers.get('Retry-After'))
            exc.response.close()
            raise limit from exc


def positive_number(value):
    return value if isinstance(value, (int, float)) and isfinite(value) and value > 0 else None


def audio_bitrate(source):
    rate = positive_number(source.get('abr'))
    if rate is None and source.get('vcodec') == 'none':
        rate = positive_number(source.get('tbr'))
    return rate


def source_bytes(source):
    return positive_number(source.get('filesize')) or positive_number(source.get('filesize_approx'))


def choose_video_formats(downloader, context, max_height, height=None):
    # Use the highest eligible source height first, preferring H.264/AAC within it.
    if context['has_merged_format'] and not any(
        fmt.get('vcodec') == 'none' and fmt.get('acodec') != 'none' for fmt in context['formats']
    ):
        # With audio available only in combined streams, retain the soundtrack.
        context = {**context, 'formats': [fmt for fmt in context['formats'] if fmt.get('acodec') != 'none']}
    limit = min(height, max_height) if height is not None else max_height
    source_height = max(
        (fmt['height'] for fmt in context['formats']
         if fmt.get('vcodec') != 'none' and not fmt.get('has_drm')
         and 0 < (fmt.get('height') or 0) <= limit),
        default=None,
    )
    if source_height is None:
        # Keep the existing input ceiling when a source must be reduced.
        selector = 'worstvideo[height<=?1080]+ba/worst[height<=?1080][vcodec!=none]/worstvideo[height<=?1080]'
    else:
        h = f'[height={source_height}]'
        selector = (
            f'bv{h}[vcodec^=avc1]+ba[ext=m4a]/b{h}[vcodec^=avc1]/'
            f'bv{h}+ba[ext=m4a]/bv{h}+ba/b{h}/bv{h}'
        )
    return downloader.build_format_selector(selector)(context)


def youtube_options(logger):
    return {
        'noplaylist': True,
        'allowed_extractors': ['youtube'],
        'js_runtimes': {'node': {}},
        'cachedir': False,
        'socket_timeout': 15,
        'retries': 2,
        'quiet': True,
        'noprogress': True,
        'nocolor': True,
        'logger': logger,
    }


def inspect_youtube(url, logger):
    # Called only after the user confirms that this access method is authorized.
    options = {**youtube_options(logger), 'format': 'b/bv/ba', 'socket_timeout': 7, 'retries': 0,
               'extractor_retries': 0, 'skip_download': True}
    with YouTubeDownloader(options) as downloader:
        return downloader, downloader.extract_info(url, download=False)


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
        'http error 401', 'http error 403',
    )):
        return 'YouTube restringió el acceso al video desde este servidor. Prueba con otro video autorizado.'
    if any(term in detail for term in ('requested format', 'no video formats')):
        return 'La calidad o el formato solicitados no están disponibles para este video.'
    if any(term in detail for term in ('timed out', 'timeout', 'connection', 'http error 5', 'name resolution')):
        return 'El servidor no pudo conectarse con YouTube. Inténtalo más tarde.'
    if any(term in detail for term in ('unavailable', 'http error 404', 'removed')):
        return 'El contenido ya no está disponible en YouTube.'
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


def convert_media(source, destination, format_type, deadline, logger, max_video_height, quality, source_audio_rate):
    tracks = json.loads(run_media_tool([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-show_entries',
        'stream=codec_type,codec_name,height,bit_rate', '-of', 'json', str(source),
    ], deadline, logger))['streams']
    audio = next((track for track in tracks if track.get('codec_type') == 'audio'), {})
    video = next((track for track in tracks if track.get('codec_type') == 'video'), {})
    args = [
        'ffmpeg', '-v', 'error', '-nostdin', '-n', '-protocol_whitelist', 'file',
        '-threads', '2', '-filter_threads', '1', '-i', str(source), '-map_metadata', '-1', '-map_chapters', '-1',
    ]
    if format_type == 'mp3':
        args += ['-map', '0:a:0', '-c:a', 'libmp3lame', '-b:a', f'{quality or 320}k', '-f', 'mp3']
    else:
        audio_codec = ['-c:a', 'copy'] if audio.get('codec_name') == 'aac' else ['-c:a', 'aac', '-b:a', '192k']
        if format_type == 'm4a':
            measured = str(audio.get('bit_rate', ''))
            if measured.isdecimal() and int(measured) > 0:
                source_audio_rate = int(measured) / 1000
            if quality is not None and not source_audio_rate:
                raise MediaError('La fuente no informa su bitrate. Elige la calidad de origen o automática.')
            if audio.get('codec_name') != 'aac' or (quality is not None and source_audio_rate > quality):
                limit = quality or 192
                bitrate = f'{max(1, int(min(limit, source_audio_rate or limit) * 1000))}'
                audio_codec = ['-c:a', 'aac', '-b:a', bitrate]
            args += ['-map', '0:a:0', *audio_codec, '-f', 'ipod']
        else:
            if not video:
                raise MediaError('El archivo recibido no contiene una pista de video compatible.')
            max_video_height = min(quality, max_video_height) if quality is not None else max_video_height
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


def download_media(url, format_type, directory, update, logger, *, max_video_height, quality=None):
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
        transfer = None
        if event['status'] == 'downloading':
            speed = positive_number(event.get('speed'))
            eta = event.get('eta')
            transfer = {
                'downloaded_bytes': positive_number(event.get('downloaded_bytes')),
                'total_bytes': positive_number(total),
                'total_estimated': not bool(event.get('total_bytes')) and bool(total),
                'speed_bps': speed,
                'eta_seconds': eta if eta == 0 else positive_number(eta),
            }
        update('descargando', percent, transfer)

    def postprocess(event):
        if event.get('status') == 'started' and event.get('postprocessor') == 'Merger':
            update('procesando', 90)

    # Use the path delivered after yt-dlp's internal merge and file moves.
    options = {
        **youtube_options(logger),
        'outtmpl': str(directory).replace('%', '%%') + os.sep + 'original.%(ext)s',
        'format': AUDIO_FORMAT,
        'progress_hooks': [progress],
        'postprocessor_hooks': [postprocess],
        'post_hooks': [files.append],
        'match_filter': filter_video,
        'fragment_retries': 2,
        'skip_unavailable_fragments': False,
        'max_filesize': MAX_SOURCE_BYTES,
    }
    if format_type == 'mp4':
        options['merge_output_format'] = 'mkv'

    with YouTubeDownloader(options) as downloader:
        if format_type == 'mp4':
            downloader.format_selector = lambda context: choose_video_formats(downloader, context, max_video_height, quality)
        try:
            info = downloader.extract_info(url, download=True)
        except DownloadError as exc:
            if format_type == 'mp4' and quality is not None and 'requested format' in str(exc).lower():
                logger.warning('yt-dlp: %s', exc)
                raise MediaError(f'No hay una pista de video compatible con el perfil de hasta {quality}p.') from exc
            raise
    if not info or len(files) != 1:
        raise MediaError('YouTube no entregó un archivo descargable dentro de los límites del servidor.')
    source = Path(files[0]).resolve()
    if source.parent != directory or not source.is_file() or not source.stat().st_size:
        raise MediaError('YouTube no entregó un archivo descargable dentro de los límites del servidor.')
    if source.stat().st_size > MAX_SOURCE_BYTES:
        raise MediaError('El video supera el tamaño máximo de origen de 150 MiB.')

    update('procesando', 95)
    destination = directory / f'archivo.{format_type}'
    selected = next(iter(info.get('requested_downloads') or []), info)
    convert_media(source, destination, format_type, deadline, logger, max_video_height, quality, audio_bitrate(selected))
    update('finalizando', 99)
    source.unlink()
    return attachment_name(info.get('title'), format_type)
