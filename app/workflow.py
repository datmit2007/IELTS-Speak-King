import argparse
import base64
from colorsys import rgb_to_hsv
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from errno import EXDEV
from html import escape
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from app_paths import (ASR_MODELS_ROOT, ASR_MODES, WEBM_CODECS, COHERE_MODELS, INSTALL_ROOT, MACOS, PYTHON_EXECUTABLE, SOURCE_ROOT, TOOLS_ROOT,
                       catalog_path, projects_path, state_path, tool_name)
from resources import reference_available

ROOT = SOURCE_ROOT
FFMPEG_BIN = TOOLS_ROOT if INSTALL_ROOT else Path(r'D:\AIs\ASR\Qwen3-ASR\.venv\Lib\site-packages\imageio_ffmpeg\binaries')
YTDLP_DIR = TOOLS_ROOT
REFERENCE_FILE = 'transcript.reference.json'
REFERENCE_LOCK = '.reference.lock'
METADATA_FIELDS = (
    'id', 'title', 'channel', 'channel_id', 'channel_url', 'uploader', 'upload_date',
    'release_date', 'webpage_url', 'view_count', 'thumbnail',
    'channel_follower_count', 'channel_is_verified',
)
METADATA_TEMPLATE = '%(.{' + ','.join((*METADATA_FIELDS, 'chapters')) + '})j'
AVATAR_NAME = 'avatar.jpg'
SCHEMA = 'english-listening/1'
MEDIA_TYPES = {'video.mp4': 'video/mp4', 'video.webm': 'video/webm'}
RATE = 16000
ABBREVIATIONS = {'mr.', 'mrs.', 'ms.', 'dr.', 'prof.', 'vs.', 'i.e.', 'e.g.'}


@dataclass
class Word:
    text: str
    start_ms: int
    end_ms: int


def media_time(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}'


def progress_line(label, current, total, speed=''):
    processed = media_time(current)
    if total:
        percent = min(100, current / total * 100)
        processed += f' / {media_time(total)} ({percent:5.1f}%)'
    if speed and speed != 'N/A':
        processed += f' | {speed}'
    # Write each progress event in one call. The worker and FFmpeg share the log pipe.
    sys.stdout.write(f'{label}: {processed}\n')
    sys.stdout.flush()


TOOL_FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if INSTALL_ROOT else 0


class WorkflowStopped(KeyboardInterrupt):
    pass


class WorkflowControl:
    def __init__(self):
        self.stopped = Event()
        self.lock = Lock()
        self.children = set()

    def watch(self, stop_file):
        while not stop_file.is_file():
            if self.stopped.wait(0.15):
                return
        with self.lock:
            self.stopped.set()
            for child in self.children:
                if child.poll() is not None:
                    continue
                try:
                    if os.name == 'nt':
                        taskkill = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
                        subprocess.run([str(taskkill), '/PID', str(child.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=5)
                    if child.poll() is None:
                        child.kill()
                except (OSError, subprocess.SubprocessError):
                    if child.poll() is None:
                        child.kill()

    def check(self):
        if self.stopped.is_set():
            raise WorkflowStopped()

    @contextmanager
    def process(self, command, **options):
        with self.lock:
            self.check()
            child = subprocess.Popen(command, creationflags=TOOL_FLAGS, **options)
            self.children.add(child)
        try:
            with child:
                yield child
        finally:
            with self.lock:
                self.children.discard(child)
        self.check()


control = WorkflowControl()


def run_tool(command, *, capture_output=False, check=False, timeout=None, **options):
    if capture_output:
        options.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with control.process(command, **options) as child:
        try:
            output, errors = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
    result = subprocess.CompletedProcess(command, child.returncode, output, errors)
    if check:
        result.check_returncode()
    return result


def run_ffmpeg(command, label, duration, *, cancel=None):
    print(f'{label} ...', flush=True)
    current = 0.0
    speed = ''
    with control.process(command, stdout=subprocess.PIPE, text=True, errors='replace') as process:
        for line in process.stdout:
            if cancel is not None and cancel.is_set():
                process.kill()
                process.wait()
                return
            key, _, value = line.rstrip().partition('=')
            if key == 'out_time_us' and value.lstrip('-').isdigit():
                current = max(0.0, int(value) / 1_000_000)
            elif key == 'speed':
                speed = value.strip()
            elif key == 'progress':
                progress_line(label, current, duration, speed)
        status = process.wait()
    if status == 0 and duration:
        progress_line(label, duration, duration, speed)
    print(flush=True)
    if status:
        raise subprocess.CalledProcessError(status, command)

def find_ffmpeg():
    bundled = YTDLP_DIR / tool_name('ffmpeg')
    if INSTALL_ROOT:
        return bundled if bundled.is_file() else None
    return shutil.which('ffmpeg') or next(FFMPEG_BIN.glob('ffmpeg*.exe'), None) or (bundled if bundled.is_file() else None)


def convert(source, folder, wave, *, importing, hevc_tags=(), webm_codecs=()):
    """Extract audio and return the playback path plus optional deferred video work."""
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise FileNotFoundError('FFmpeg was not found.')
    probe = run_tool([str(ffmpeg), '-hide_banner', '-i', str(source)],
                           capture_output=True, text=True, errors='replace').stderr
    duration_match = re.search(r'Duration:\s*(\d+):(\d+):([\d.]+)', probe)
    duration = (int(duration_match[1]) * 3600 + int(duration_match[2]) * 60
                + float(duration_match[3])) if duration_match else None
    video_info = re.findall(r'^\s+Stream .*? Video:\s*(\w+)([^\r\n]*)', probe, re.M)
    video_tracks = [codec for codec, _ in video_info]
    audio_tracks = re.findall(r'^\s+Stream .*? Audio:\s*(\w+)', probe, re.M)
    if not video_tracks or not audio_tracks:
        raise ValueError('The input needs a video track and an audio track.')
    # On Mac, only keep standard 8-bit WebM confirmed by the current player.
    supported = (f'{video_tracks[0]}-{audio_tracks[0]}' in webm_codecs
                 and re.search(r'\byuv420p\b', video_info[0][1]))
    webm_passthrough = ((not MACOS or supported) and source.suffix.lower() == '.webm'
                        and video_tracks[0] in ('vp8', 'vp9', 'av1')
                        and audio_tracks[0] in ('opus', 'vorbis')
                        and 'attached pic' not in probe)
    hevc = (video_tracks[0] == 'hevc' and video_info[0][1].startswith(' (Main)')
            and any(f'({tag} /' in video_info[0][1] for tag in hevc_tags))
    mp4_copy = ((video_tracks[0] == 'h264' or hevc)
                and audio_tracks[0] == 'aac' and 'attached pic' not in probe)
    mp4_passthrough = source.suffix.lower() == '.mp4' and mp4_copy
    # Recognition only needs the original audio. Defer all video work until it can run concurrently.
    extract_audio(source, wave, ffmpeg, duration)
    if importing and len(video_tracks) == len(audio_tracks) == 1 and (webm_passthrough or mp4_passthrough):
        return folder / f'video{source.suffix.lower()}', None
    hardware = None
    if webm_passthrough:
        media = folder / 'video.webm'
        codecs = ['-c', 'copy']
        flags = []
        label = '[1/4] Copying WebM streams'
    else:
        media = folder / 'video.mp4'
        flags = ['-movflags', '+faststart']
        label = '[1/4] Preparing MP4'
        if mp4_copy:
            codecs = ['-c', 'copy']
            if hevc:
                label = '[1/4] Copying HEVC streams'
        else:
            settings = ['-pix_fmt', 'yuv420p', '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2', '-c:a', 'aac']
            codecs = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', *settings]
            if MACOS:
                hardware = ['-c:v', 'h264_videotoolbox', '-allow_sw', '0', '-q:v', '65', *settings]
    command = [str(ffmpeg), '-v', 'error', '-nostdin', '-nostats', '-progress', 'pipe:1']
    command += ['-i', str(source), '-map', '0:V:0', '-map', '0:a:0']

    def prepare_video(cancel):
        if hardware:
            try:
                run_ffmpeg(command + hardware + flags + [str(media)], label + ' (VideoToolbox)', duration, cancel=cancel)
                return
            except subprocess.CalledProcessError:
                control.check()
                if cancel.is_set():
                    return
                media.unlink(missing_ok=True)
                print('[1/4] Retrying MP4 with libx264', flush=True)
        run_ffmpeg(command + codecs + flags + [str(media)], label, duration, cancel=cancel)

    return media, prepare_video


def transcribe_with_video(video_task, wave, primary, language, role):
    cancel = Event()

    def render_video():
        try:
            if video_task and not cancel.is_set():
                video_task(cancel)
            if not cancel.is_set():
                print('Video: prepared', flush=True)
        except Exception:
            if primary.poll() is None:
                primary.terminate()
            raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        print('Video: ready for transcription', flush=True)
        video = pool.submit(render_video)
        try:
            words, duration = transcribe(wave, primary, language)
            if not words:
                raise ValueError('The selected model did not detect any words in this video.')
        except Exception as error:
            cancel.set()
            video.result()
            print(f'\nModel: {role} error {error}', flush=True)
            raise
        print(f'\nModel: {role} complete', flush=True)
        video.result()
    control.check()
    return words, duration


def extract_audio(media, wave, ffmpeg, duration):
    run_ffmpeg([str(ffmpeg), '-v', 'error', '-nostdin', '-nostats', '-progress', 'pipe:1',
                '-i', str(media), '-map', '0:a:0', '-vn', '-ac', '1',
                '-af', f'aresample={RATE}:async=1:first_pts=0', '-c:a', 'pcm_s16le', str(wave)],
               'Extracting audio', duration)


def audio_chunks(wave):
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(wave) as audio:
        total = len(audio)
        if not total or audio.samplerate != RATE:
            raise ValueError('No usable audio was extracted.')
        start = 0
        nominal = 20 * RATE
        while start < total:
            end = min(nominal, total)
            if total - end <= 2 * RATE:
                end = total
            elif end < total:
                first, half = nominal - 2 * RATE, RATE // 25
                audio.seek(first - half)
                samples = audio.read(4 * RATE + 2 * half, dtype='float32')
                candidates = range(0, 4 * RATE, RATE // 40)
                offset = min(candidates, key=lambda i: np.mean(samples[i:i + 2 * half] ** 2))
                end = first + offset
            audio.seek(start)
            samples = audio.read(end - start, dtype='float32')
            yield round(start * 1000 / RATE), round(end * 1000 / RATE), round(total * 1000 / RATE), samples
            start = end
            nominal += 20 * RATE


def make_cues(words):
    group = []
    count = 0
    for i, word in enumerate(words):
        group.append(word)
        next_word = words[i + 1] if i + 1 < len(words) else None
        gap = next_word.start_ms - word.end_ms if next_word is not None else 0
        elapsed = word.end_ms - group[0].start_ms
        sentence = bool(re.search(r'[.!?]["”’)]?$', word.text)) and word.text.casefold() not in ABBREVIATIONS
        clause = bool(re.search(r'[,;:]["”’)]?$', word.text)) or gap >= 260
        at_sentence_end = sentence and (elapsed >= 2000 or len(group) >= 7)
        at_clause_end = clause and (elapsed >= 3100 or len(group) >= 10)
        at_limit = len(group) >= 14 or (next_word is not None and next_word.end_ms - group[0].start_ms > 5000)
        if next_word is None or gap >= 900 or at_sentence_end or at_clause_end or at_limit:
            count += 1
            yield dict(id=f's{count:04d}', en=' '.join(w.text for w in group), vi='',
                       start_ms=group[0].start_ms, end_ms=group[-1].end_ms,
                       words=[asdict(w) for w in group])
            group = []


def validate(data):
    if data.get('schema') != SCHEMA or data.get('media') not in MEDIA_TYPES:
        raise ValueError('Select transcript.json from an IELTS Speak King project.')
    if not isinstance(data.get('title'), str) or not data['title'].strip() or not data.get('cues'):
        raise ValueError('The transcript needs a title and at least one cue.')
    previous_end = 0
    ids = set()
    for cue in data['cues']:
        if (not isinstance(cue['vi'], str) or not isinstance(cue['en'], str)
                or not cue['en'] or not cue['words'] or cue['id'] in ids):
            raise ValueError(f'Invalid or duplicate cue: {cue.get("id")}')
        ids.add(cue['id'])
        if cue['start_ms'] != cue['words'][0]['start_ms'] or cue['end_ms'] != cue['words'][-1]['end_ms']:
            raise ValueError(f'Cue boundaries disagree with its word timings: {cue["id"]}')
        for w in cue['words']:
            if (not isinstance(w['text'], str) or not w['text'].strip()
                    or not previous_end <= w['start_ms'] < w['end_ms'] <= data['duration_ms']):
                raise ValueError(f'Invalid word timestamp: {cue["id"]}')
            previous_end = w['end_ms']


def safe_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')


def write_page(output, contents):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent,
                                     suffix='.tmp', delete=False) as temp:
        path = Path(temp.name)
        temp.write(contents)
    try:
        path.replace(output)
    finally:
        path.unlink(missing_ok=True)


def source_metadata(values):
    result = {}
    if not isinstance(values, dict):
        return result
    for key in METADATA_FIELDS:
        value = values.get(key)
        if key in ('view_count', 'channel_follower_count'):
            if type(value) is int and value >= 0:
                result[key] = value
        elif key == 'channel_is_verified':
            if type(value) is bool:
                result[key] = value
        elif isinstance(value, str) and value.strip() and value != 'NA':
            result[key] = value.strip()
    return result


def source_chapters(values):
    if not isinstance(values, list):
        return []
    chapters = {}
    for chapter in values:
        if not isinstance(chapter, dict):
            continue
        start, title = chapter.get('start_time'), chapter.get('title')
        if type(start) in (int, float) and isfinite(start) and start >= 0 and isinstance(title, str) and title.strip():
            chapters[round(start * 1000)] = title.strip()
    return [dict(start_ms=start, title=title) for start, title in sorted(chapters.items())]


def save_thumbnail(metadata, destination):
    url = metadata.get('thumbnail', '')
    if urlsplit(url).scheme not in ('http', 'https'):
        return False
    try:
        with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=12) as response:
            image = response.read(8 * 1024 * 1024 + 1)
        if not 0 < len(image) <= 8 * 1024 * 1024:
            return False
        with tempfile.TemporaryDirectory(prefix='.poster-', dir=destination.parent) as temp:
            source = Path(temp) / 'thumbnail'
            target = Path(temp) / 'poster.jpg'
            source.write_bytes(image)
            run_tool([str(YTDLP_DIR / tool_name('ffmpeg')), '-v', 'error', '-nostdin',
                            '-i', str(source), '-frames:v', '1', '-update', '1', str(target)],
                           capture_output=True, check=True, timeout=12)
            target.replace(destination)
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def youtube_channel_url(metadata):
    channel_id = metadata.get('channel_id', '')
    if re.fullmatch(r'UC[A-Za-z0-9_-]{22}', channel_id):
        return 'https://www.youtube.com/channel/' + channel_id
    try:
        url = urlsplit(metadata.get('channel_url', ''))
    except ValueError:
        return ''
    if (url.hostname in ('www.youtube.com', 'youtube.com', 'm.youtube.com')
            and re.fullmatch(r'/(?:channel/UC[A-Za-z0-9_-]{22}|@[^/]+)/*', url.path)):
        return 'https://www.youtube.com' + url.path.rstrip('/')
    return ''


def downloader_options():
    deno = YTDLP_DIR / tool_name('deno')
    args = ['--js-runtimes', f'deno:{deno}'] if deno.is_file() else []
    env = dict(os.environ)
    if INSTALL_ROOT:
        env['DENO_DIR'] = str(state_path(ROOT) / 'deno')
    return args, env


def youtube_channel_info(channel):
    args, env = downloader_options()
    try:
        result = run_tool(
            [str(YTDLP_DIR / tool_name('yt-dlp')), *args, '--ignore-config', '--no-cache-dir', '--flat-playlist',
             '--playlist-items', '1', '--skip-download', '--socket-timeout', '8',
             '--retries', '0', '--extractor-retries', '0', '--encoding', 'utf-8',
             '--print', 'playlist:%(.{channel_follower_count,channel_is_verified,thumbnails})j', '--', channel],
            capture_output=True, encoding='utf-8', check=True, timeout=25, env=env)
        info = json.loads(result.stdout.splitlines()[0]) if result.stdout.strip() else {}
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def save_avatar(images, folder):
    destination = folder / AVATAR_NAME
    try:
        if not isinstance(images, list):
            return False
        for image in reversed(images):
            if not isinstance(image, dict):
                continue
            url = urlsplit(image.get('url') or '')
            if url.scheme != 'https' or url.netloc not in ('yt3.googleusercontent.com', 'yt3.ggpht.com'):
                continue
            if (image.get('id') != 'avatar_uncropped'
                    and not (image.get('width') and image['width'] == image.get('height')
                             and image.get('preference', 0) >= 0)):
                continue
            avatar = f'https://{url.netloc}{url.path.split("=")[0]}=s160-c'
            with urlopen(Request(avatar, headers={'User-Agent': 'Mozilla/5.0'}), timeout=8) as response:
                contents = response.read(1024 * 1024 + 1)
            if not 0 < len(contents) <= 1024 * 1024:
                continue
            with tempfile.TemporaryDirectory(prefix='.avatar-', dir=folder) as temp:
                source = Path(temp) / 'image'
                target = Path(temp) / AVATAR_NAME
                source.write_bytes(contents)
                run_tool([str(YTDLP_DIR / tool_name('ffmpeg')), '-v', 'error', '-nostdin',
                                '-i', str(source), '-frames:v', '1', '-update', '1', str(target)],
                               capture_output=True, check=True, timeout=10)
                target.replace(destination)
            return True
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return False
    return False


def enrich_youtube_channel(metadata, folder, *, refresh=False):
    channel = youtube_channel_url(metadata)
    if not channel:
        return metadata
    updated = {**metadata, 'channel_url': channel}
    needs_avatar = not (folder / AVATAR_NAME).is_file()
    if refresh or needs_avatar or 'channel_follower_count' not in updated:
        info = youtube_channel_info(channel)
        updated.update(source_metadata(info))
        if needs_avatar:
            save_avatar(info.get('thumbnails'), folder)
    return updated


def refresh_channel_info(projects):
    saved = missing = 0
    for folder in sorted(projects.iterdir()):
        transcript = folder / 'transcript.json'
        if not folder.is_dir() or folder.name.startswith('.') or not transcript.is_file():
            continue
        try:
            data = json.loads(transcript.read_text(encoding='utf-8-sig'))
            if data.get('schema') != SCHEMA:
                continue
            metadata = source_metadata(data.get('metadata'))
            if not youtube_channel_url(metadata):
                continue
        except (OSError, ValueError, TypeError):
            continue
        updated = enrich_youtube_channel(metadata, folder, refresh=True)
        if updated != metadata:
            data['metadata'] = updated
            write_page(transcript, json.dumps(data, ensure_ascii=False, indent=2))
        if 'channel_follower_count' in updated:
            saved += 1
            print(f'Channel subscribers: {updated["channel_follower_count"]} — {folder.name}', flush=True)
        else:
            missing += 1
            print(f'Channel subscriber count unavailable: {folder.name}', flush=True)
    if projects == projects_path(ROOT) / 'asr':
        refresh_library()
    print(f'YouTube subscriber counts: {saved} available, {missing} unavailable.', flush=True)


def refresh_thumbnails(projects):
    updated = unavailable = 0
    for folder in sorted(projects.iterdir()):
        transcript = folder / 'transcript.json'
        if not folder.is_dir() or folder.name.startswith('.') or not transcript.is_file():
            continue
        try:
            data = json.loads(transcript.read_text(encoding='utf-8-sig'))
            if data.get('schema') != SCHEMA:
                continue
            metadata = source_metadata(data.get('metadata'))
        except (OSError, ValueError, TypeError):
            continue
        if not metadata.get('thumbnail'):
            continue
        if save_thumbnail(metadata, folder / 'poster.jpg'):
            updated += 1
            print(f'Thumbnail updated: {folder.name}', flush=True)
        else:
            unavailable += 1
            print(f'Thumbnail unavailable: {folder.name}', flush=True)
    if projects == projects_path(ROOT) / 'asr':
        refresh_library()
    print(f'Thumbnails: {updated} updated, {unavailable} unavailable.', flush=True)


def poster_color(ffmpeg, poster):
    if not ffmpeg or not poster.is_file():
        return None
    try:
        pixels = run_tool(
            [str(ffmpeg), '-v', 'error', '-nostdin', '-i', str(poster), '-frames:v', '1',
             '-vf', 'scale=48:27:flags=area', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'],
            capture_output=True, check=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None

    hues = {}
    for red, green, blue in zip(pixels[::3], pixels[1::3], pixels[2::3]):
        hue, saturation, _ = rgb_to_hsv(red, green, blue)
        brightest = max(red, green, blue)
        chroma = brightest - min(red, green, blue)
        if brightest < 66 or chroma < 36 or saturation < .32:
            continue
        hues.setdefault(round(hue * 12) % 12, []).append((chroma ** 2 * saturation ** 2, red, green, blue))
    # Favor a recognizable accent over dark backgrounds, but ignore isolated colored pixels.
    candidates = [group for group in hues.values() if len(group) >= 12]
    if not candidates:
        return None
    dominant = max(candidates, key=lambda group: sum(pixel[0] for pixel in group))
    total_weight = sum(pixel[0] for pixel in dominant)
    channels = [round(sum(pixel[0] * pixel[index] for pixel in dominant) / total_weight) for index in (1, 2, 3)]
    return '#' + ''.join(f'{channel:02x}' for channel in channels)


def refresh_library():
    projects = projects_path(ROOT) / 'asr'
    ffmpeg = find_ffmpeg()
    entries = []
    for folder in projects.iterdir() if projects.is_dir() else ():
        if folder.name.startswith('.') or not folder.is_dir():
            continue
        transcript = folder / 'transcript.json'
        if not transcript.is_file() or not (folder / 'index.html').is_file():
            continue
        try:
            data = json.loads(transcript.read_text(encoding='utf-8-sig'))
            media_name = data['media']
            if data.get('schema') != SCHEMA or media_name not in MEDIA_TYPES:
                continue
            media = folder / media_name
            if not media.is_file():
                continue
            title, duration = data['title'], int(data['duration_ms'])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        poster = folder / 'poster.jpg'
        if ffmpeg and not poster.is_file():
            with tempfile.NamedTemporaryFile(dir=folder, suffix='.jpg', delete=False) as temp:
                target = Path(temp.name)
            try:
                offset = min(3, max(0, duration / 2000))
                run_tool([str(ffmpeg), '-v', 'error', '-nostdin', '-y', '-ss', str(offset),
                                '-i', str(media), '-map', '0:V:0', '-frames:v', '1',
                                '-vf', 'scale=480:-2', '-q:v', '4', str(target)],
                               capture_output=True, check=False)
                if target.stat().st_size:
                    target.replace(poster)
            finally:
                target.unlink(missing_ok=True)
        avatar = folder / AVATAR_NAME
        entries.append((transcript.stat().st_ctime_ns, dict(folder=folder.name, title=title,
                          duration=duration, poster=poster.is_file(), poster_color=poster_color(ffmpeg, poster),
                          avatar='data:image/jpeg;base64,' + base64.b64encode(avatar.read_bytes()).decode('ascii')
                          if avatar.is_file() else None,
                          previous_folder=data.get('previous_folder'),
                          metadata=source_metadata(data.get('metadata')))))
    entries.sort(key=lambda entry: (-entry[0], entry[1]['title'].casefold()))
    catalog = catalog_path(ROOT)
    catalog.parent.mkdir(parents=True, exist_ok=True)
    write_page(catalog,
               'window.listeningCatalog = ' + safe_json([item for _, item in entries]) + ';'+ chr(10))


def chapter_previews(chapters, media):
    if not chapters:
        return []
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        return chapters
    result = []
    for chapter in chapters:
        preview = dict(chapter)
        try:
            frame = run_tool(
                [str(ffmpeg), '-v', 'error', '-nostdin', '-ss', str(chapter['start_ms'] / 1000),
                 '-i', str(media), '-map', '0:V:0', '-frames:v', '1', '-vf', 'scale=224:-2',
                 '-c:v', 'mjpeg', '-q:v', '4', '-f', 'image2pipe', 'pipe:1'],
                capture_output=True, check=True, timeout=8).stdout
            if frame:
                preview['thumbnail'] = 'data:image/jpeg;base64,' + base64.b64encode(frame).decode('ascii')
        except (OSError, subprocess.SubprocessError):
            pass
        result.append(preview)
    return result


def render(transcript, library_folder=None, *, media_source=None):
    data = json.loads(transcript.read_text(encoding='utf-8-sig'))
    validate(data)
    folder = transcript.parent
    media = media_source or folder / data['media']
    if not media.is_file():
        raise FileNotFoundError(f'Video file is missing: {media}')
    if library_folder is None and folder.parent == projects_path(ROOT) / 'asr':
        library_folder = folder.name
    chapters = chapter_previews(data.get('chapters'), media)
    output = folder / 'index.html'
    write_page(output, player_document(data, library_folder=library_folder, chapters=chapters))
    return output


def player_document(data, *, library_folder=None, chapters=(), offline=False):
    source = './' + data['media']
    words, cues = [], []
    for cue in data['cues']:
        words.extend(dict(text=w['text'], start=w['start_ms'], end=w['end_ms']) for w in cue['words'])
        cues.append(dict(id=cue['id'], endWord=len(words), en=cue['en'], vi=cue['vi']))
    tokens = {'TITLE': escape(data['title']), 'VIDEO': source,
              'LESSON_DATA': safe_json(dict(words=words, cues=cues, chapters=chapters, offline=offline))}
    tokens.update(LIBRARY_CSS='', HOME_LINK='', RECOMMENDATIONS='')
    if library_folder is not None:
        tokens['PLAYER_CSS'] = '<link rel="stylesheet" href="../../../roboto.css"><link rel="stylesheet" href="../../../player.css">'
        tokens['PLAYER_SCRIPT'] = '<script src="../../../player.js"></script>'
        tokens['LIBRARY_CSS'] = '<link rel="stylesheet" href="../../../library.css">'
        tokens['HOME_LINK'] = '<a class="home-link" target="_top" href="../../../../index.html">Home</a>'
        tokens['RECOMMENDATIONS'] = (
            '<section id="watch-recommendations" class="library library-section" aria-labelledby="watch-next">'
            '<h2 id="watch-next">Up next</h2><div id="library-list" class="library-grid"></div></section>'
            '<script src="../../../catalog.js"></script>'
            '<script src="../../../library.js" data-root="../../../../" data-current="'
            + escape(library_folder, quote=True) + '"></script>'
        )
    else:
        css = (ROOT / 'app' / 'roboto.css').read_text(encoding='utf-8') + '\n' + (ROOT / 'app' / 'player.css').read_text(encoding='utf-8')
        js = (ROOT / 'app' / 'player.js').read_text(encoding='utf-8')
        tokens['PLAYER_CSS'] = f'<style>\n{css}</style>'
        tokens['PLAYER_SCRIPT'] = f'<script>\n{js}</script>'
    template = (ROOT / 'app' / 'player.html').read_text(encoding='utf-8')
    return re.sub(r'%%([A-Z_]+)%%', lambda m: tokens[m[1]], template)


def display_title(stem, video_id=''):
    if video_id:
        # Older folders truncated the download basename, sometimes in the middle of the ID.
        stem = re.sub(r'\s+\[([A-Za-z0-9_-]{4,11})\]?$', lambda match:
                      '' if video_id.startswith(match[1]) else match[0], stem)
    return re.sub(r'\s+\[[A-Za-z0-9_-]{11}\](?:\.f\d+)?$', '', stem).strip() or 'Video'


def folder_label(title):
    label = title.strip(' .')[:100].rstrip(' .<>:"/\\|?*')
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', label) or 'Video'
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]', label.split('.')[0], re.I):
        label = '_' + label
    return label


def youtube_id(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    parts = parsed.path.strip('/').split('/')
    if host == 'youtu.be':
        candidate = parts[0]
    elif host == 'youtube.com' or host.endswith('.youtube.com'):
        candidate = (parts[1] if len(parts) > 1 and parts[0] in {'shorts', 'live', 'embed'}
                     else parse_qs(parsed.query).get('v', [''])[0])
    else:
        return ''
    return candidate if re.fullmatch(r'[A-Za-z0-9_-]{11}', candidate) else ''


@contextmanager
def asr_worker(role):
    python = INSTALL_ROOT / 'Runtime/cohere' / PYTHON_EXECUTABLE if INSTALL_ROOT else Path(sys.executable)
    env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONUTF8='1')
    print(f'\nModel: {role} loading', flush=True)
    with control.process([str(python), '-B', '-u', str(Path(__file__).with_name('asr_worker.py')),
                          role, str(os.getpid())], stdin=subprocess.PIPE, encoding='utf-8', env=env) as worker:
        try:
            yield worker
        finally:
            if not worker.stdin.closed:
                worker.stdin.close()
            try:
                worker.wait(timeout=3)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


def run_recognition(worker, wave, output, language, *, text_only=False, speaker_count=None):
    try:
        request = [str(wave.resolve()), str(output.resolve()), language, text_only]
        if speaker_count is not None:
            request.append(speaker_count)
        worker.stdin.write(json.dumps(request) + '\n')
        worker.stdin.flush()
    except BrokenPipeError:
        pass
    status = worker.wait()
    control.check()
    if status or not output.is_file():
        raise RuntimeError('The speech recognition worker stopped before it finished.')


def transcribe_text(source, output, mode, language, speaker_count=None):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise ValueError('Install FFmpeg to extract audio.')
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        wave = Path(temp) / 'audio.wav'
        try:
            extract_audio(source, wave, ffmpeg, None)
        except subprocess.CalledProcessError:
            raise ValueError('Could not read audio. Choose a file with a playable audio track.') from None
        with asr_worker(mode) as worker:
            run_recognition(worker, wave, output, language, text_only=True, speaker_count=speaker_count)


def transcribe(wave, worker, language):
    output = wave.with_suffix('.json')
    run_recognition(worker, wave, output, language)
    data = json.loads(output.read_text(encoding='utf-8'))
    return [Word(**word) for word in data['words']], data['duration_ms']


def matches_lesson(data, identity, mode, language):
    if data.get('schema') != SCHEMA:
        return False
    if data.get('model') != COHERE_MODELS[ASR_MODES[mode]].lower():
        return False
    if data.get('language', 'en') != language:
        return False
    saved = data.get('input') or {}
    if saved == identity:
        return True
    video_id = youtube_id(identity.get('url', ''))
    return bool(video_id and video_id == youtube_id(saved.get('url', '')))


def present(page, open_page):
    print(f'App: {page}', flush=True)
    print(f'Transcript: {page.with_name("transcript.json")}', flush=True)
    if open_page:
        try:
            if MACOS:
                subprocess.run(['/usr/bin/open', str(page)], check=True)
            else:
                os.startfile(page)
        except (OSError, subprocess.SubprocessError) as error:
            print(f'Could not open the player: {error}', flush=True)


def reference_transcript(media, duration, wave=None):
    from filelock import FileLock, Timeout

    output = media.with_name(REFERENCE_FILE)
    try:
        with FileLock(str(media.with_name(REFERENCE_LOCK)), timeout=0):
            primary = json.loads(media.with_name('transcript.json').read_text(encoding='utf-8-sig'))
            if primary.get('finalized'):
                print('\nModel: reference skipped', flush=True)
                return
            language = primary.get('language', 'en')
            state = json.loads(output.read_text(encoding='utf-8')) if output.is_file() else None
            if state and state['status'] == 'complete' and state.get('language', 'en') == language:
                print('\nModel: reference complete', flush=True)
                return
            available = (reference_available(INSTALL_ROOT) if INSTALL_ROOT
                         else (ASR_MODELS_ROOT / COHERE_MODELS['full'] / 'model.safetensors').is_file())
            if not available:
                print('\nModel: reference skipped pack-missing', flush=True)
                return
            try:
                with ExitStack() as stack:
                    worker = stack.enter_context(asr_worker('reference'))
                    if wave is None:
                        ffmpeg = find_ffmpeg()
                        if ffmpeg is None:
                            raise FileNotFoundError('FFmpeg was not found.')
                        temp = stack.enter_context(tempfile.TemporaryDirectory(prefix='.reference-', dir=media.parent))
                        wave = Path(temp) / 'audio.wav'
                        extract_audio(media, wave, ffmpeg, duration / 1000)
                    run_recognition(worker, wave, output, language)
            except (OSError, RuntimeError, KeyboardInterrupt) as error:
                print(f'\nModel: reference error {error}', flush=True)
                if output.is_file():
                    state = json.loads(output.read_text(encoding='utf-8'))
                    if state['status'] != 'complete':
                        state['status'] = 'interrupted'
                        write_page(output, json.dumps(state, ensure_ascii=False, indent=2))
                raise
            print(f'\nModel: reference complete', flush=True)
            print(f'Reference transcript: {output}', flush=True)
    except Timeout:
        print('\nModel: reference skipped', flush=True)
        print(f'A reference pass is already processing this video: {output}', flush=True)


def reopen_lesson(transcript, data, open_page, mode):
    page = render(transcript)
    print(f'\nModel: {ASR_MODES[mode]} skipped reused', flush=True)
    present(page, open_page)
    if mode == 'both':
        reference_transcript(transcript.with_name(data['media']), data['duration_ms'])


def finalize_lesson(transcript):
    from filelock import FileLock, Timeout

    folder = transcript.parent
    reference = folder / REFERENCE_FILE
    try:
        with FileLock(str(folder / REFERENCE_LOCK), timeout=0):
            data = json.loads(transcript.read_text(encoding='utf-8-sig'))
            validate(data)
            if any(not cue['vi'].strip() for cue in data['cues']):
                raise ValueError('Finish the Vietnamese translation before finalizing.')
            if reference.is_file():
                state = json.loads(reference.read_text(encoding='utf-8'))
                if state['status'] != 'complete':
                    raise ValueError('Finish the reference transcript before finalizing.')
            page = render(transcript)
            data['finalized'] = True
            write_page(transcript, json.dumps(data, ensure_ascii=False, indent=2))
            reference.unlink(missing_ok=True)
    except Timeout:
        raise ValueError('The reference is still running. Finalize after it finishes.') from None
    return page


def local_source_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Select the original video file.')
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def move_selected_video(source, destination, stamp):
    if local_source_stamp(source) != stamp:
        raise ValueError('The selected video changed during processing. Its original location was kept.')
    try:
        source.rename(destination)
    except OSError as error:
        if error.errno != EXDEV:
            raise
        shutil.copy2(source, destination)
        if local_source_stamp(source) != stamp or destination.stat().st_size != stamp[2]:
            raise ValueError('The selected video changed while copying. Its original location was kept.')
        source.unlink()


def prepare(source, projects, *, open_page, mode='both', identity=None, metadata=None, chapters=(), poster=None, primary=None,
            source_stamp=None, language='en', hevc_tags=(), webm_codecs=()):
    role = ASR_MODES[mode]
    if source_stamp is not None and local_source_stamp(source) != source_stamp:
        raise ValueError('The selected video changed. Select it again.')
    projects.mkdir(parents=True, exist_ok=True)
    importing = identity is None
    if importing:
        existing = source.parent / 'transcript.json'
        if source.parent.parent == projects and existing.is_file():
            data = json.loads(existing.read_text(encoding='utf-8-sig'))
            if source.name in (data['media'], data.get('source_video')):
                if data.get('language', 'en') == language:
                    return reopen_lesson(existing, data, open_page, mode)
                importing = False
        identity = dict(path=str(source), size=source.stat().st_size, mtime=source.stat().st_mtime_ns)
    metadata = metadata or {}
    title = display_title(metadata.get('title') or source.stem, metadata.get('id', ''))
    label = folder_label(title)
    for i in range(1, 10000):
        project = projects / (label if i == 1 else f'{label} ({i})')
        if not project.exists():
            break
        transcript = project / 'transcript.json'
        if transcript.is_file():
            old = json.loads(transcript.read_text(encoding='utf-8-sig'))
            if source_stamp is None and matches_lesson(old, identity, mode, language):
                print('Reusing the existing transcript and translations.', flush=True)
                if primary is not None:
                    primary.stdin.close()
                    primary.terminate()
                    primary.wait()
                return reopen_lesson(transcript, old, open_page, mode)
    else:
        raise RuntimeError('Too many projects with the same name.')

    with ExitStack() as stack:
        if primary is None:
            primary = stack.enter_context(asr_worker(role))
        temp = stack.enter_context(tempfile.TemporaryDirectory(prefix='.preparing-', dir=projects))
        staging = Path(temp) / 'project'
        staging.mkdir()
        wave = Path(temp) / 'audio.wav'
        print(f'Input: {source.name}', flush=True)
        media, video_task = convert(source, staging, wave, importing=importing, hevc_tags=hevc_tags,
                                    webm_codecs=webm_codecs)
        use_original = video_task is None
        words, duration = transcribe_with_video(video_task, wave, primary, language, role)
        data = dict(schema=SCHEMA, title=title, media=media.name, input=identity,
                    duration_ms=duration, model=COHERE_MODELS[role].lower(), language=language, cues=list(make_cues(words)))
        if chapters:
            data['chapters'] = [chapter for chapter in chapters if chapter['start_ms'] < duration]
        if importing and not use_original:
            data['source_video'] = f'source{source.suffix.lower()}'
        if metadata:
            data['metadata'] = enrich_youtube_channel(metadata, staging)
        if poster is not None and poster.is_file():
            shutil.copyfile(poster, staging / 'poster.jpg')
        elif metadata:
            save_thumbnail(metadata, staging / 'poster.jpg')
        transcript = staging / 'transcript.json'
        transcript.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print('[4/4] Building the listening page ...', flush=True)
        managed = projects == projects_path(ROOT) / 'asr'
        render(transcript, library_folder=project.name if managed else None,
               media_source=source if use_original else None)
        # Publish and place the original together. A stop during this commit
        # leaves the finished video available and can still skip the reference.
        control.check()
        staging.rename(project)
        if importing:
            destination = project / data.get('source_video', media.name)
            try:
                if source_stamp is None:
                    shutil.move(source, destination)
                else:
                    move_selected_video(source, destination, source_stamp)
            except (OSError, ValueError, KeyboardInterrupt):
                if source.is_file() or not destination.is_file():
                    project.rename(staging)
                raise
            print(f'Moved source video to: {destination}', flush=True)
        present(project / 'index.html', open_page)
        if managed:
            refresh_library()
        if mode == 'both':
            control.check()
            reference_transcript(project / media.name, duration, wave)


def download_lesson(url, projects, *, open_page, mode='both', language='en', hevc_tags=(), webm_codecs=()):
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Enter a valid HTTP or HTTPS video URL.')

    downloader = YTDLP_DIR / tool_name('yt-dlp')
    projects.mkdir(parents=True, exist_ok=True)
    identity = {'url': url}
    for folder in projects.iterdir():
        if not folder.is_dir() or folder.name.startswith('.'):
            continue
        transcript = folder / 'transcript.json'
        if not transcript.is_file():
            continue
        try:
            data = json.loads(transcript.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if (matches_lesson(data, identity, mode, language)
                and data.get('media') in MEDIA_TYPES and (folder / data['media']).is_file()):
            print('Reusing the existing video project and translations.', flush=True)
            metadata = source_metadata(data.get('metadata'))
            if metadata:
                updated = enrich_youtube_channel(metadata, folder)
                if updated != metadata:
                    data['metadata'] = updated
                    write_page(transcript, json.dumps(data, ensure_ascii=False, indent=2))
            if projects == projects_path(ROOT) / 'asr':
                refresh_library()
            return reopen_lesson(transcript, data, open_page, mode)

    if not downloader.is_file():
        raise FileNotFoundError(f'yt-dlp was not found at {downloader}')
    with tempfile.TemporaryDirectory(prefix='.downloading-', dir=projects) as temp, asr_worker(ASR_MODES[mode]) as primary:
        download = Path(temp)
        manifest = download / 'downloaded-path.txt'
        metadata_file = download / 'downloaded-metadata.json'
        print('Downloading one video with yt-dlp ...', flush=True)
        args, env = downloader_options()
        command = [str(downloader), *args, '--ignore-config', '--no-playlist', '--no-simulate',
                   '--windows-filenames', '--encoding', 'utf-8', '--ffmpeg-location', str(YTDLP_DIR),
                   '-o', str(download / '%(title).120B.%(ext)s'),
                   '--write-thumbnail', '--convert-thumbnails', 'jpg',
                   '-o', 'thumbnail:' + str(download / 'poster.%(ext)s'),
                   '--print-to-file', 'after_move:filepath', str(manifest),
                   '--print-to-file', 'after_move:' + METADATA_TEMPLATE, str(metadata_file), '--', url]
        run_tool(command, check=True, env=env)
        files = manifest.read_text(encoding='utf-8-sig').splitlines() if manifest.is_file() else []
        if len(files) != 1:
            raise ValueError('yt-dlp did not report exactly one completed video.')
        source = Path(files[0]).resolve(strict=True)
        if source.parent != download.resolve() or not source.is_file():
            raise ValueError('yt-dlp returned an unexpected video path.')
        print('Download complete. Preparing the video project ...', flush=True)
        values = json.loads(metadata_file.read_text(encoding='utf-8-sig')) if metadata_file.is_file() else {}
        metadata = source_metadata(values)
        chapters = source_chapters(values.get('chapters')) if isinstance(values, dict) else []
        return prepare(source, projects, open_page=open_page, identity=identity, metadata=metadata, chapters=chapters,
                       poster=download / 'poster.jpg', primary=primary, mode=mode, language=language,
                       hevc_tags=hevc_tags, webm_codecs=webm_codecs)


def main():
    parser = argparse.ArgumentParser(description='Download or transcribe a video, or rebuild its player page.')
    parser.add_argument('path', nargs='?', help='Video URL, local file, or transcript.json')
    parser.add_argument('--asr-mode', choices=ASR_MODES, default='both',
                        help='Choose the primary model, or run Nano followed by a separate reference pass')
    parser.add_argument('--projects', type=Path, default=projects_path(ROOT) / 'asr')
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--text-output', type=Path, help='Transcribe local audio or video directly to a new TXT file')
    parser.add_argument('--speaker-count', type=int, choices=range(17),
                        help='Known number of speakers for Text only, or 0 to turn off speaker detection')
    parser.add_argument('--webm-codec', action='append', default=[],
                        choices=WEBM_CODECS, help='WebM video/audio pair supported by the player')
    parser.add_argument('--hevc-tag', action='append', default=[], choices=('hev1', 'hvc1'),
                        help='Keep compatible HEVC Main video for players that support this MP4 codec tag')
    parser.add_argument('--language', choices=('auto', 'vi', 'en'))
    parser.add_argument('--finalize', action='store_true', help='Finalize a translated transcript.json and remove its reference transcript')
    parser.add_argument('--reference-only', action='store_true', help='Run the Cohere reference pass for an existing lesson without rebuilding it')
    parser.add_argument('--refresh-library', action='store_true')
    parser.add_argument('--refresh-channel-info', '--refresh-avatars', action='store_true',
                        help='Refresh channel metadata and fetch missing avatars for existing YouTube projects.')
    parser.add_argument('--refresh-thumbnails', action='store_true', help='Fetch source thumbnails for existing video projects.')
    args = parser.parse_args()
    if args.speaker_count is not None and args.text_output is None:
        parser.error('--speaker-count requires --text-output')
    if args.refresh_thumbnails:
        refresh_thumbnails(args.projects.resolve())
        return
    if args.refresh_channel_info:
        refresh_channel_info(args.projects.resolve())
        return
    if args.refresh_library:
        refresh_library()
        return
    raw = args.path
    if raw is None:
        raw = input('Paste a video URL or drop a video or transcript.json, then press Enter: ')
    stamp = os.environ.get('SPEAK_KING_IMPORT_STAMP')
    if stamp is None:
        raw = raw.strip().strip('"')
    if not raw:
        return
    projects = args.projects.resolve()
    if args.text_output:
        output = args.text_output.resolve()
        if output.suffix.lower() != '.txt' or output.exists():
            parser.error('Choose a new TXT file for the transcript.')
        if args.asr_mode == 'both':
            parser.error('Select nano or full for a text transcript.')
        transcribe_text(Path(raw).resolve(strict=True), output, args.asr_mode, args.language or 'auto', args.speaker_count)
        return
    if args.finalize:
        transcript = Path(raw).resolve(strict=True)
        if not transcript.is_file() or transcript.name.lower() != 'transcript.json':
            parser.error('--finalize requires the lesson transcript.json.')
        page = finalize_lesson(transcript)
        if transcript.parent.parent == projects_path(ROOT) / 'asr':
            refresh_library()
        present(page, not args.no_open)
        return
    if args.reference_only:
        transcript = Path(raw).resolve(strict=True)
        if not transcript.is_file() or transcript.name.lower() != 'transcript.json':
            parser.error('--reference-only requires the lesson transcript.json.')
        data = json.loads(transcript.read_text(encoding='utf-8-sig'))
        validate(data)
        present(transcript.with_name('index.html'), False)
        reference_transcript(transcript.with_name(data['media']), data['duration_ms'])
        return
    if re.match(r'^https?://', raw, flags=re.I):
        download_lesson(raw, projects, open_page=not args.no_open, mode=args.asr_mode, language=args.language or 'en',
                        hevc_tags=args.hevc_tag, webm_codecs=args.webm_codec)
        return
    path = Path(raw) if stamp is not None else Path(raw).resolve(strict=True)
    if not path.is_file():
        parser.error('Select a video file or transcript.json.')
    if path.suffix.lower() == '.json':
        page = render(path)
        if path.parent.parent == projects_path(ROOT) / 'asr':
            refresh_library()
        present(page, not args.no_open)
    else:
        prepare(path, projects, open_page=not args.no_open, mode=args.asr_mode,
                source_stamp=json.loads(stamp) if stamp else None, language=args.language or 'en',
                hevc_tags=args.hevc_tag, webm_codecs=args.webm_codec)


if __name__ == '__main__':
    stop_file = os.environ.get('SPEAK_KING_STOP_FILE')
    if stop_file:
        Thread(target=control.watch, args=(Path(stop_file),), daemon=True).start()
    try:
        main()
    except WorkflowStopped:
        raise SystemExit('Stopped by request.') from None
    except (EOFError, KeyboardInterrupt):
        raise SystemExit('Cancelled.') from None
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'Error: {error}') from error
