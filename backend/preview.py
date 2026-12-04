import re
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import requests
from yt_dlp.utils import DownloadError

from media import (
    AUDIO_FORMAT, M4A_BITRATES, MAX_DURATION_SECONDS, MAX_SOURCE_BYTES, MP3_BITRATES, VIDEO_HEIGHTS,
    YouTubeRateLimit, audio_bitrate, choose_video_formats, inspect_youtube, positive_number, source_bytes,
    youtube_error_message,
)


class PreviewError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class PreviewCache:
    def __init__(self):
        self.lock = Lock()
        self.entries = OrderedDict()
        self.pending = {}

    def get(self, key, load):
        with self.lock:
            entry = self.entries.get(key)
            if entry and entry[0] > monotonic():
                self.entries.move_to_end(key)
                return entry[1]
            future = self.pending.get(key)
            if future is None and len(self.pending) >= 2:
                raise PreviewError('Hay otras vistas previas en curso. Inténtalo de nuevo en unos segundos.', 429)
            leader = future is None
            if leader:
                future = self.pending[key] = Future()
        if not leader:
            try:
                return future.result(timeout=12)
            except TimeoutError as exc:
                raise PreviewError('La consulta de la vista previa sigue en curso.', 503) from exc
        try:
            result = load()
            with self.lock:
                self.entries[key] = (monotonic() + 180, result)
                self.entries.move_to_end(key)
                if len(self.entries) > 64:
                    self.entries.popitem(last=False)
            future.set_result(result)
            return result
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self.lock:
                del self.pending[key]


def duration_seconds(iso):
    match = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', iso or '')
    if match:
        return sum(int(part or 0) * unit for part, unit in zip(match.groups(), (86400, 3600, 60, 1))) or None
    return None


def thumbnail_url(value):
    try:
        url = urlsplit(value or '')
    except ValueError:
        return None
    hostname = url.hostname or ''
    if (url.scheme == 'https' and url.netloc == hostname and
            (hostname in {'ytimg.com', 'img.youtube.com'} or hostname.endswith('.ytimg.com'))):
        return value
    return None


def get_json(endpoint, params, headers=None):
    try:
        response = requests.get(endpoint, params=params, headers=headers, timeout=(3, 5), allow_redirects=False)
        if response.status_code == 429:
            raise YouTubeRateLimit.from_header(response.headers.get('Retry-After'))
        if response.status_code in (401, 403, 404) and headers is None:
            raise PreviewError('YouTube no ofrece una vista previa para este video.', 404)
        if response.status_code != 200:
            raise PreviewError('No se pudo consultar la vista previa de YouTube.', 502)
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        raise PreviewError('No se pudo consultar la vista previa de YouTube.', 502) from exc


def data_api_metadata(video_id, api_key):
    data = get_json('https://www.googleapis.com/youtube/v3/videos', {
        'part': 'snippet,contentDetails', 'id': video_id,
        'fields': 'items(snippet(title,channelTitle,thumbnails),contentDetails(duration))',
    }, {'X-Goog-Api-Key': api_key})
    if not data.get('items'):
        raise PreviewError('YouTube Data API no devolvió metadatos para este video.', 404)
    video = data['items'][0]
    snippet = video.get('snippet', {})
    thumbnails = snippet.get('thumbnails', {})
    thumbnail = next((thumbnails[key].get('url') for key in ('high', 'medium', 'default') if key in thumbnails), None)
    return (snippet.get('title'), snippet.get('channelTitle'), thumbnail,
            duration_seconds(video.get('contentDetails', {}).get('duration')))


def public_metadata(video_id, url, api_key):
    if api_key:
        try:
            return data_api_metadata(video_id, api_key), None
        except PreviewError:
            notice = 'YouTube Data API no respondió con metadatos. Se muestra la ficha básica.'
    else:
        notice = None
    data = get_json('https://www.youtube.com/oembed', {'url': url, 'format': 'json'})
    return (data.get('title'), data.get('author_name'), data.get('thumbnail_url'), None), notice


def option(value, label, size=None, **details):
    return {'value': value, 'label': label, 'estimated_bytes': round(size) if size else None, **details}


def encoded_size(duration, bitrate):
    return duration * bitrate * 1000 / 8 if duration and bitrate else None


def estimated_mp4(selected, max_height, duration):
    tracks = selected.get('requested_formats') or [selected]
    sizes = []
    for track in tracks:
        video, audio = track.get('vcodec') or 'none', track.get('acodec') or 'none'
        if video != 'none' and (not video.startswith(('avc1', 'h264')) or
                                 not 0 < (track.get('height') or 0) <= max_height):
            return None
        if audio != 'none' and not audio.startswith(('mp4a', 'aac')):
            return None
        size = source_bytes(track)
        if not size:
            rate = positive_number(track.get('tbr'))
            if not rate and video == 'none':
                rate = audio_bitrate(track)
            if not rate and audio == 'none':
                rate = positive_number(track.get('vbr'))
            size = encoded_size(duration, rate)
        if not size:
            return None
        sizes.append(size)
    return sum(sizes)


def available_qualities(duration, max_height, downloader=None, info=None):
    mp3 = [option(rate, f'{rate} kbps', encoded_size(duration, rate))
           for rate in reversed(MP3_BITRATES)]
    m4a = [option(None, 'AAC automático'), *(option(rate, f'Hasta {rate} kbps') for rate in M4A_BITRATES)]
    heights = [height for height in VIDEO_HEIGHTS if height <= max_height]
    mp4 = [option(None, 'Mejor calidad disponible'),
           *(option(height, f'Hasta {height}p · sin verificar', verified=False) for height in heights)]
    if not info or info.get('live_status') in {'is_live', 'is_upcoming', 'post_live'} or (
            duration and duration > MAX_DURATION_SECONDS):
        return {'mp3': mp3, 'm4a': m4a, 'mp4': mp4}

    formats = [fmt for fmt in info.get('formats', []) if not fmt.get('has_drm') and
               (source_bytes(fmt) or 0) <= MAX_SOURCE_BYTES]
    context = {
        'formats': formats,
        'has_merged_format': any('none' not in (fmt.get('vcodec'), fmt.get('acodec')) for fmt in formats),
        'incomplete_formats': (all(fmt.get('vcodec') == 'none' for fmt in formats) or
                               all(fmt.get('acodec') == 'none' for fmt in formats)),
    }
    audio = next(iter(downloader.build_format_selector(AUDIO_FORMAT)(context)), {})
    source_rate = audio_bitrate(audio)
    is_aac = (audio.get('acodec') or '').startswith(('mp4a', 'aac'))
    original_size = source_bytes(audio) if is_aac and audio.get('vcodec') == 'none' else None
    if is_aac:
        m4a[0] = option(None, 'AAC automático · conserva el origen', original_size or encoded_size(duration, source_rate))
    elif source_rate:
        m4a[0] = option(None, 'AAC automático', encoded_size(duration, min(source_rate, 192)))
    if source_rate:
        for index, rate in enumerate(M4A_BITRATES, start=1):
            copies_aac = is_aac and rate >= source_rate
            size = (original_size if copies_aac else None) or encoded_size(duration, min(rate, source_rate))
            m4a[index] = option(rate, f'Hasta {rate} kbps', size)

    for index, height in enumerate((None, *heights)):
        selected = next(iter(choose_video_formats(downloader, context, max_height, height)), None)
        if not selected:
            continue
        tracks = selected.get('requested_formats') or [selected]
        if sum(source_bytes(track) or 0 for track in tracks) > MAX_SOURCE_BYTES:
            continue
        size = estimated_mp4(selected, height if height is not None else max_height, duration)
        if height is None:
            mp4[0] = option(None, 'Mejor calidad disponible', size)
        else:
            verified = any(track.get('height') == height and track.get('vcodec') != 'none' for track in tracks)
            label = f'{height}p · verificada' if verified else f'Hasta {height}p · sin pista nativa'
            mp4[index] = option(height, label, size, verified=verified)
    return {'mp3': mp3, 'm4a': m4a, 'mp4': mp4}


def read_preview(url, video_id, api_key, inspect_tracks, max_height, logger):
    downloader = info = None
    notice = None
    if inspect_tracks:
        try:
            downloader, info = inspect_youtube(url, logger)
        except DownloadError as exc:
            notice = youtube_error_message(exc)
    if info:
        title = info.get('title')
        channel = info.get('channel') or info.get('uploader')
        thumbnail = info.get('thumbnail')
        duration = positive_number(info.get('duration'))
        if duration is None and api_key:
            try:
                _, _, _, duration = data_api_metadata(video_id, api_key)
            except PreviewError:
                pass
    else:
        try:
            (title, channel, thumbnail, duration), public_notice = public_metadata(video_id, url, api_key)
        except PreviewError as exc:
            if notice:
                raise PreviewError(notice, 502) from exc
            raise
        notice = notice or public_notice
    return {
        'title': title,
        'channel': channel,
        'thumbnail_url': thumbnail_url(thumbnail),
        'duration_seconds': duration,
        'formats_verified': info is not None,
        'notice': notice,
        'qualities': available_qualities(duration, max_height, downloader, info),
    }
