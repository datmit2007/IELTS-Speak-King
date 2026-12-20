"""Local browser UI adapter for ASR and the existing local TTS workers."""

import argparse
from contextlib import ExitStack
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import isfinite
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import urlopen
import uuid
import webbrowser

from app_paths import ASR_MODES, WEBM_CODECS, INSTALL_ROOT, MACOS, SOURCE_ROOT, app_home, catalog_path, projects_path, state_path
from resources import ResourceDownloads, base_status, reference_available
import storage
import tts_library
from tts_session import TTSSession

ROOT = SOURCE_ROOT
PORT = 8765
APP_ID = 'english-listening-local/1'
ASR_LANES = {*ASR_MODES.values(), 'reference'}
VIDEO_JOBS = ('asr', 'asr_reference')
VIDEO_EXTENSIONS = {'.mp4', '.webm', '.mkv', '.mov', '.avi', '.m4v', '.mpg', '.mpeg',
                    '.wmv', '.ts', '.mts', '.m2ts', '.flv', '.ogv', '.3gp'}
IMPORT_TOKEN = os.environ.get('SPEAK_KING_IMPORT_TOKEN')
AUDIO_EXTENSIONS = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.oga', '.opus', '.wma',
                    '.aif', '.aiff', '.amr', '.mka', '.weba', '.caf', '.m4b'}


class BusyError(Exception):
    pass


class Jobs:
    def __init__(self, state_dir=None):
        self.directory = state_dir or state_path(ROOT)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.session = TTSSession(self.directory)
        self.job = None
        saved = self.directory / 'job.json'
        if saved.is_file():
            try:
                job = json.loads(saved.read_text(encoding='utf-8'))
                if set(job.get('models', {})) - ASR_LANES:
                    return
                self.job = job
                if self.job['status'] in ('uploading', 'running'):
                    if job.get('kind') in VIDEO_JOBS and (job.get('stopping') or self.stop_file(job).exists()):
                        self.finish_video_stop(job)
                    elif job.get('kind') == 'text':
                        self.clean_text_files(job)
                        if transcript_path(job['id']).is_file():
                            self.update(status='complete', stage='complete', message='Your transcript is ready.')
                        else:
                            self.update(status='error', message='Processing was interrupted. Select the file again.')
                    elif job.get('lesson') and job.get('stage') == 'reference':
                        models = {**job.get('models', {}), 'reference': dict(status='error', detail='interrupted')}
                        self.update(status='complete', stage='complete', models=models,
                                    message='Your video is ready. Run the reference pass to continue.')
                    else:
                        self.update(status='error', message='Processing was interrupted. Add the source again to continue.')
            except (OSError, ValueError, KeyError):
                self.job = None

    def snapshot(self):
        with self.lock:
            return dict(self.job) if self.job else None

    def watch_progress(self):
        with self.lock:
            try:
                entries = json.loads((self.directory / 'watch-progress.json').read_text(encoding='utf-8'))
                return entries if isinstance(entries, dict) else {}
            except (FileNotFoundError, ValueError):
                return {}

    def write_watch_progress(self, entries):
        path = self.directory / 'watch-progress.json'
        draft = path.with_suffix('.tmp')
        draft.write_text(json.dumps(entries, ensure_ascii=False), encoding='utf-8')
        draft.replace(path)

    def save_watch_progress(self, data):
        if not isinstance(data, dict):
            raise ValueError('Choose a saved video.')
        folder, seconds, stamp = data.get('folder'), data.get('time'), data.get('updated')
        if (not isinstance(folder, str) or type(seconds) not in (int, float) or not 0 <= seconds <= 1e9
                or not isfinite(seconds) or type(stamp) is not int or not 0 <= stamp < 2**53):
            raise ValueError('Invalid playback position.')
        with self.lock:
            if not any(item['folder'] == folder for item in catalog()):
                raise ValueError('Choose a saved video.')
            entries = self.watch_progress()
            previous = entries.get(folder)
            if isinstance(previous, dict) and previous.get('updated', 0) >= stamp:
                return
            entries[folder] = dict(time=seconds, finished=data.get('finished') is True, updated=stamp)
            self.write_watch_progress(entries)

    def update(self, *, persist=True, **changes):
        with self.lock:
            self.job.update(changes)
            if persist:
                target = self.directory / 'job.json'
                temporary = target.with_suffix('.tmp')
                temporary.write_text(json.dumps(self.job, ensure_ascii=False), encoding='utf-8')
                temporary.replace(target)

    def stop_file(self, job):
        if not re.fullmatch(r'[a-f0-9]{32}', job['id']):
            raise ValueError('Invalid processing job.')
        return self.directory / (job['id'] + '.stop')

    def clean_video_upload(self, job):
        folder = self.stop_file(job).with_suffix('')
        if folder.is_dir() and not folder.is_symlink() and folder.resolve() == folder.parent.resolve() / folder.name:
            shutil.rmtree(folder)

    def finish_video_stop(self, job):
        with self.lock:
            try:
                self.clean_video_upload(job)
            except OSError:
                self.update(status='error', stopping=False, message='Processing stopped. Could not clear the temporary upload.')
                return
            self.stop_file(job).unlink(missing_ok=True)
            self.update(status='stopped', stopping=False,
                        message='Processing stopped. Your video is still in the library.' if self.job.get('lesson')
                        else 'Processing stopped. Your original file was kept.')

    def video_action(self, data, *, dismiss):
        with self.lock:
            job = self.job
            if (not isinstance(data, dict) or not job or data.get('id') != job['id']
                    or job.get('kind') not in VIDEO_JOBS):
                raise BusyError('This video task is no longer current.')
            if dismiss:
                if job['status'] not in ('error', 'stopped') and not (
                        job['status'] == 'complete' and job.get('models', {}).get('reference', {}).get('status') == 'error'):
                    raise BusyError('This task cannot be dismissed.')
                self.clean_video_upload(job)
                self.stop_file(job).unlink(missing_ok=True)
                (self.directory / 'job.json').unlink(missing_ok=True)
                self.job = None
            elif job['status'] in ('uploading', 'running'):
                self.stop_file(job).touch()
                self.update(stopping=True)
            return self.snapshot()

    def reserve(self, name, uploading=False, kind='asr', asr_mode='both', language=None, hevc_tags=(), webm_codecs=(),
                speaker_count=None):
        with self.lock:
            if self.job and self.job['status'] in ('uploading', 'running'):
                raise BusyError('Another item is being processed. Please wait for it to finish.')
            self.job = dict(id=uuid.uuid4().hex, name=name, status='uploading' if uploading else 'running',
                            stage='upload' if uploading else 'starting', message='Receiving video…' if uploading else 'Starting…',
                            lesson=None, kind=kind, audio_ids=[], audio_day=None, created=time.time())
            if kind in ('asr', 'text'):
                self.job['asr_mode'] = asr_mode
                self.job['language'] = language or ('auto' if kind == 'text' else 'en')
            if kind == 'asr' and webm_codecs:
                self.job['webm_codecs'] = webm_codecs
            if kind == 'asr' and hevc_tags:
                self.job['hevc_tags'] = hevc_tags
            if kind == 'text':
                self.job['uploaded'] = uploading
                if speaker_count is not None:
                    self.job['speaker_count'] = speaker_count
            self.update()
            return self.snapshot()

    def start(self, source, *, source_stamp=None):
        self.update(status='running', stage='starting', message='Starting…')
        arguments = (str(source),) if source_stamp is None else (str(source), source_stamp)
        threading.Thread(target=self.run, args=arguments, daemon=True).start()

    def consume(self, line):
        line = line.strip()
        if not line:
            return
        state_event = re.fullmatch(r'Model: (nano|full|reference) (loading|ready|transcribing|complete|skipped|error)(?: (.*))?', line)
        if state_event:
            model, status, detail = state_event.groups()
            models = dict(self.snapshot().get('models', {}))
            if status == 'error' and models.get(model, {}).get('status') == 'error':
                return
            models[model] = dict(status=status, detail=(detail or '')[:1000])
            self.update(persist=False, models=models)
            return
        changes = {'message': line[-1000:]}
        mode = self.snapshot().get('asr_mode', 'both')
        if line.startswith('Speaker detection unavailable:'):
            changes.update(speaker_warning=True, message='Continuing without speaker breaks.')
        elif line.startswith('App: '):
            page = Path(line[5:]).resolve()
            if page.name == 'index.html' and page.parent.parent == projects_path(ROOT) / 'asr' and page.is_file():
                changes.update(lesson=page.parent.name, stage='reference' if mode == 'both' else 'rendering',
                               message='Your video is ready.')
        elif line.startswith('Audio: '):
            entry = Path(line[7:]).resolve()
            if entry.parent.parent == projects_path(ROOT) / 'tts':
                data = tts_library.read_entry(entry)
                changes.update(audio_day=data['date'], audio_ids=[*self.snapshot().get('audio_ids', []), data['id']])
        elif line.startswith('[TTS]'):
            changes['stage'] = 'tts_loading' if 'Loading' in line else 'tts_generating'
        elif line.startswith('[Reference] Transcribing'):
            changes['stage'] = 'reference'
        elif line.startswith('[Reference]'):
            return
        elif line.startswith('[4/4]'):
            changes['stage'] = 'rendering'
        elif line == 'Video: prepared':
            changes['video_stage'] = 'prepared'
        elif line.startswith('[3/4]') or line.startswith('Video: ready'):
            changes['stage'] = ASR_MODES[mode]
        elif 'Extracting audio' in line:
            changes['stage'] = 'audio'
        elif '[1/4]' in line or 'Preparing the video project' in line or 'Preparing the listening' in line:
            changes['stage'] = 'preparing'
        elif line.startswith(('[download]', 'Downloading one video', '[Merger]')):
            changes['stage'] = 'download'
        stage = changes.get('stage')
        match = re.search(r'(\d+(?:\.\d+)?)%', line) if stage else None
        if stage in ('download', 'preparing', 'audio', *ASR_LANES):
            lane = stage if stage in ASR_LANES else 'video'
            snapshot = self.snapshot()
            percentages = dict(snapshot.get('percentages', {}))
            if lane == 'video':
                changes['video_stage'] = stage
                if stage == 'preparing' and snapshot['stage'] in ('nano', 'full'):
                    changes.pop('stage')
            if match or stage != (snapshot.get('video_stage') if lane == 'video' else snapshot['stage']):
                percentages[lane] = min(100, float(match[1])) if match else None
                changes['percentages'] = percentages
        self.update(persist='lesson' in changes or 'audio_ids' in changes, **changes)

    def clean_text_files(self, job):
        if not re.fullmatch(r'[a-f0-9]{32}', job['id']):
            raise ValueError('Invalid transcription job.')
        (self.directory / (job['id'] + '.txt')).unlink(missing_ok=True)
        # Only browser uploads have a temporary source owned by this job.
        folder = self.directory / job['id']
        if job.get('uploaded') and folder.is_dir() and folder.resolve() == folder:
            source = folder / ('source' + Path(job['name']).suffix.lower())
            source.unlink(missing_ok=True)
            folder.rmdir()

    def run(self, source, source_stamp=None):
        job = self.snapshot()
        log = self.directory / (job['id'] + '.log')
        text_output = self.directory / (job['id'] + '.txt') if job['kind'] == 'text' else None
        try:
            if job.get('kind') in ('tts', 'tts_model', 'tts_unload'):
                with log.open('w+b') as stream:
                    output = storage.JobLog(stream)
                    def relay(line):
                        output.write(line.rstrip() + '\n')
                        self.consume(line)
                    if job['kind'] == 'tts':
                        self.session.generate(Path(source), on_line=relay)
                        if not self.snapshot()['audio_ids']:
                            raise RuntimeError('No audio files were produced.')
                        message = 'Your audio is ready. The model is still loaded.'
                    elif job['kind'] == 'tts_model':
                        self.session.load(source, on_line=relay)
                        message = 'Your model is ready.'
                    else:
                        self.session.unload()
                        message = 'Model released.'
                self.update(status='complete', stage='complete', message=message)
                return
            # Reserve holds the shared processing slot until resident TTS has exited.
            self.session.unload()
            env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', HF_HUB_OFFLINE='1')
            env.pop('SPEAK_KING_IMPORT_TOKEN', None)
            env.pop('SPEAK_KING_STOP_FILE', None)
            stop_file = self.stop_file(job) if job['kind'] in VIDEO_JOBS else None
            if stop_file:
                env['SPEAK_KING_STOP_FILE'] = str(stop_file)
                if stop_file.exists():
                    self.finish_video_stop(job)
                    return
            if source_stamp is not None:
                env['SPEAK_KING_IMPORT_STAMP'] = json.dumps(source_stamp)
            command = [sys.executable, '-B', '-u', str(ROOT / 'app' / 'workflow.py'), source, '--no-open']
            mode = job.get('asr_mode', 'both')
            if job['kind'] == 'asr_reference':
                command.append('--reference-only')
            elif mode != 'both':
                command.extend(('--asr-mode', mode))
            if text_output:
                command.extend(('--text-output', str(text_output), '--language', job['language']))
                if job.get('speaker_count') is not None:
                    command.extend(('--speaker-count', str(job['speaker_count'])))
            elif job['kind'] == 'asr':
                command.extend(('--language', job.get('language', 'en')))
                for codec in job.get('webm_codecs', ()):
                    command.extend(('--webm-codec', codec))
                for tag in job.get('hevc_tags', ()):
                    command.extend(('--hevc-tag', tag))
            with log.open('w+b') as stream:
                output = storage.JobLog(stream)
                with subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
                    for line in process.stdout:
                        output.write(line)
                        self.consume(line)
                    result = process.wait()
            with self.lock:
                if stop_file and stop_file.exists():
                    self.finish_video_stop(job)
                    return
                self.finish_run(job, mode, text_output, result)
        except Exception as error:
            with self.lock:
                if job['kind'] in VIDEO_JOBS and self.stop_file(job).exists():
                    self.finish_video_stop(job)
                else:
                    self.update(status='error', message=str(error))
        finally:
            if text_output:
                self.clean_text_files(job)

    def finish_run(self, job, mode, text_output, result):
        finished = self.snapshot()
        reference = finished.get('models', {}).get('reference', {}).get('status')
        if result and not (finished['lesson'] and reference == 'error'):
            message = finished.get('models', {}).get(ASR_MODES[mode], {}).get('detail') or finished['message']
            self.update(status='error', message=message if message.startswith('Error:') else 'Processing stopped. ' + message)
        elif text_output:
            text = text_output.read_text(encoding='utf-8').strip()
            if not text:
                raise ValueError('No speech was detected in this file.')
            entry = {key: job[key] for key in ('id', 'name', 'asr_mode', 'language', 'created')}
            entry.update(schema='english-listening/text/1', text=text)
            with self.lock:
                tts_library.write_json(transcript_path(job['id']), entry)
                self.update(status='complete', stage='complete', message='Your transcript is ready.')
        elif not finished['lesson']:
            self.update(status='error', message='Processing finished without producing a video project.')
        else:
            message = {'complete': 'The video and reference transcript are ready.',
                       'error': 'Your video is ready. The reference transcript could not finish.'}.get(reference, 'Your video is ready.')
            self.update(status='complete', stage='complete', message=message)


def transcript_path(item_id):
    if not isinstance(item_id, str) or not re.fullmatch(r'[a-f0-9]{32}', item_id):
        raise ValueError('Choose a saved transcript.')
    folder = projects_path(ROOT) / 'transcripts'
    path = folder / (item_id + '.json')
    if folder.resolve() != folder or path.is_symlink():
        raise ValueError('Choose a transcript inside the library.')
    return path


def read_transcript(item_id):
    entry = json.loads(transcript_path(item_id).read_text(encoding='utf-8'))
    if (not isinstance(entry, dict) or entry.get('schema') != 'english-listening/text/1'
            or entry.get('id') != item_id or not isinstance(entry.get('text'), str)
            or not isinstance(entry.get('name'), str) or not isinstance(entry.get('created'), (int, float))):
        raise ValueError('Invalid transcript.')
    return entry


def transcripts():
    entries = []
    for path in (projects_path(ROOT) / 'transcripts').glob('*.json'):
        try:
            entry = read_transcript(path.stem)
        except (OSError, ValueError):
            continue
        entry['preview'] = entry.pop('text')[:140]
        entries.append(entry)
    return sorted(entries, key=lambda entry: entry['created'], reverse=True)


def delete_transcript(data, jobs):
    if not isinstance(data, dict) or data.get('confirmed') is not True:
        raise ValueError('Confirm permanent deletion first.')
    item_id = data.get('id')
    with jobs.lock:
        path = transcript_path(item_id)
        if jobs.job and jobs.job['id'] == item_id and jobs.job['status'] in ('uploading', 'running'):
            raise BusyError('This transcript is still being created.')
        if path.exists():
            read_transcript(item_id)
            path.unlink()
        if jobs.job and jobs.job['id'] == item_id and jobs.job['kind'] == 'text':
            (jobs.directory / 'job.json').unlink(missing_ok=True)
            jobs.job = None
    return dict(deleted=item_id)


def catalog():
    try:
        contents = catalog_path(ROOT).read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    return json.loads(contents.partition('=')[2].strip().removesuffix(';'))


def delete_project(data, jobs):
    if not isinstance(data, dict) or data.get('confirmed') is not True:
        raise ValueError('Confirm that you understand this deletion is permanent.')
    folder = data.get('folder')
    if not isinstance(folder, str) or not folder or folder in ('.', '..') or any(c in folder for c in '/\\:\x00'):
        raise ValueError('Choose a video from your library.')
    with jobs.lock:
        if jobs.job and jobs.job['status'] in ('uploading', 'running'):
            raise BusyError('Wait for the current task to finish before deleting a project.')
        entries = catalog()
        if not any(item['folder'] == folder for item in entries):
            raise ValueError('This video is no longer in your library. Refresh the page.')
        projects = (projects_path(ROOT) / 'asr').resolve(strict=True)
        if not projects.is_relative_to(app_home(ROOT).resolve()):
            raise ValueError('The ASR library must stay inside this app folder.')
        original = projects / folder
        target = original.resolve(strict=True)
        # Verify the final absolute directory before any recursive deletion.
        if target.parent != projects or target.name != folder or original.is_symlink() or not target.is_dir():
            raise ValueError('The project must be a direct folder inside the ASR library.')
        if not (target / 'transcript.json').is_file() or not (target / 'index.html').is_file():
            raise ValueError('This folder is not a saved video project.')
        entries = [item for item in entries if item['folder'] != folder]
        destination = catalog_path(ROOT)
        temporary = destination.with_suffix('.tmp')
        try:
            temporary.write_text('window.listeningCatalog = ' + json.dumps(entries, ensure_ascii=False) + ';\n', encoding='utf-8')
            shutil.rmtree(target)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
        if jobs.job and jobs.job.get('lesson') == folder:
            jobs.job = None
            (jobs.directory / 'job.json').unlink(missing_ok=True)
        progress = jobs.watch_progress()
        if folder in progress:
            del progress[folder]
            jobs.write_watch_progress(progress)
        return dict(deleted=folder, catalog=entries)


def delete_audio(data, jobs):
    if not isinstance(data, dict) or data.get('confirmed') is not True:
        raise ValueError('Confirm that you want to permanently delete this audio.')
    day, clip = data.get('day'), data.get('id')
    if (not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day)
            or not isinstance(clip, str) or not re.fullmatch(r'[a-f0-9]{32}', clip)):
        raise ValueError('Choose an audio clip from your library.')
    with jobs.lock:
        if jobs.job and jobs.job['status'] in ('uploading', 'running'):
            raise BusyError('Wait for the current task to finish before deleting audio.')
        projects = (projects_path(ROOT) / 'tts').resolve()
        folder = projects / day
        metadata = folder / (clip + '.json')
        media = folder / (clip + '.wav')
        if (not projects.is_relative_to(app_home(ROOT).resolve()) or folder.resolve() != folder
                or any(path.resolve().parent != folder or path.is_symlink() for path in (metadata, media))):
            raise ValueError('The audio must be inside this app’s audio library.')
        try:
            tts_library.read_entry(metadata)
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            raise ValueError('This audio is no longer in your library. Refresh the page.') from None

        pending = metadata.with_suffix('.deleting')
        metadata.rename(pending)
        try:
            media.unlink()
        except OSError:
            pending.rename(metadata)
            raise
        pending.unlink()

        job = jobs.job
        if job and job.get('audio_day') == day and clip in job.get('audio_ids', []):
            ids = job['audio_ids']
            index = ids.index(clip)
            texts = job.get('texts', [])
            jobs.update(audio_ids=[item for item in ids if item != clip], texts=texts[:index] + texts[index+1:])
        return dict(deleted=clip)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, jobs):
        self.jobs = jobs
        self.resources = ResourceDownloads(INSTALL_ROOT)
        super().__init__(address, Handler)
        self.origin = f'http://127.0.0.1:{self.server_port}'

    def server_close(self):
        super().server_close()
        self.jobs.session.unload()

    def resource_state(self):
        return {**self.resources.snapshot(), 'models': tts_library.model_options(),
                'asr_modes': {mode: base_status(INSTALL_ROOT, mode) for mode in ASR_MODES}}

    def cleanup(self, selection=None):
        with self.jobs.lock:
            job = self.jobs.job or {}
            if job.get('status') in ('uploading', 'running'):
                raise BusyError('Wait for the current task to finish before cleaning up storage.')
            groups = storage.inventory(self.jobs.directory, projects_path(ROOT) / 'asr',
                                       current_id=job.get('id'), saved_folders={item['folder'] for item in catalog()})
            preview = {group.preview()['id']: group for group in groups}
            if selection is None:
                return dict(groups=[group.preview() for group in groups])
            if (not isinstance(selection, dict) or selection.get('confirmed') is not True
                    or not isinstance(selection.get('ids'), list) or not selection['ids']
                    or any(not isinstance(key, str) for key in selection['ids'])):
                raise ValueError('Select items and confirm permanent deletion.')
            keys = dict.fromkeys(selection['ids'])
            if any(key not in preview for key in keys):
                raise BusyError('Storage contents changed. Refresh the preview before deleting.')
            return storage.remove([preview[key] for key in keys])


def supported_webm(value):
    pairs = value.split(',') if isinstance(value, str) else ()
    return [codec for codec in WEBM_CODECS if codec in pairs]


def supported_hevc_tags(value):
    tags = value.split(',') if isinstance(value, str) else ()
    return [tag for tag in ('hev1', 'hvc1') if tag in tags]


def video_language(selection):
    if selection is None:
        return 'en'
    if selection not in ('auto', 'vi', 'en'):
        raise ValueError('Choose a spoken language.')
    return selection


def video_mode(selection, source_type):
    if selection is not None and (not isinstance(selection, str) or selection not in ASR_MODES):
        raise ValueError('Choose a speech-to-text model.')
    availability = base_status(INSTALL_ROOT, selection or 'nano')
    if not availability[source_type]:
        raise ValueError('Install the required resources: ' + ', '.join(availability['missing']) + '.')
    return selection or 'both'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def json(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def valid_host(self):
        return self.headers.get('Host') == urlsplit(self.server.origin).netloc

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.valid_host():
            return self.json(403, {'error': 'Local app access only.'})
        path = unquote(urlsplit(self.path).path)
        legacy = path.startswith('/Projects/')
        if path.startswith('/app/Projects/'):
            folder = path.split('/')[3]
            legacy = bool(folder) and not folder.startswith('.') and folder not in ('asr', 'tts', 'voices')
        if legacy:
            self.send_response(308)
            remainder = path.removeprefix('/app').removeprefix('/Projects/')
            self.send_header('Location', quote('/app/Projects/asr/' + remainder, safe='/'))
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if path == '/api/health':
            return self.json(200, {'app': APP_ID, 'root': str(app_home(ROOT))})
        if path == '/api/job':
            return self.json(200, {'job': self.server.jobs.snapshot(), 'session': self.server.jobs.session.snapshot()})
        if path == '/api/storage':
            try:
                return self.json(200, self.server.cleanup())
            except BusyError as error:
                return self.json(409, {'error': str(error)})
            except (OSError, ValueError) as error:
                return self.json(500, {'error': str(error)})
        if path == '/api/tts/session':
            return self.json(200, self.server.jobs.session.snapshot())
        if path == '/api/catalog':
            return self.json(200, catalog())
        if path == '/api/projects/export':
            return self.export_project(parse_qs(urlsplit(self.path).query).get('folder', [''])[0])
        if path == '/api/transcripts':
            return self.json(200, transcripts())
        if path.startswith('/api/transcripts/'):
            try:
                return self.json(200, read_transcript(path.removeprefix('/api/transcripts/')))
            except (OSError, ValueError):
                return self.json(404, {'error': 'Transcript unavailable. Refresh the library.'})
        if path == '/api/watch-progress':
            return self.json(200, self.server.jobs.watch_progress())
        if path == '/api/tts/models':
            return self.json(200, tts_library.model_options())
        if path == '/api/resources':
            return self.json(200, self.server.resource_state())
        if path == '/api/tts/reference-voices':
            return self.json(200, tts_library.reference_voice_options())
        if path == '/api/tts/presets':
            return self.json(200, tts_library.voice_design_options())
        if path == '/api/audio':
            return self.json(200, tts_library.days(projects_path(ROOT) / 'tts'))
        if path.startswith('/api/audio/'):
            try:
                return self.json(200, tts_library.entries(projects_path(ROOT) / 'tts', path[11:]))
            except ValueError as error:
                return self.json(400, {'error': str(error)})
        relative = Path(path.lstrip('/') or 'index.html')
        parts = relative.parts
        if relative == Path('app/catalog.js') and INSTALL_ROOT:
            storage = state_path(ROOT)
            target = catalog_path(ROOT).resolve()
            if storage.resolve().is_relative_to(app_home(ROOT).resolve()) and target.is_relative_to(storage.resolve()) and target.is_file():
                return self.file(target)
        if (relative in (Path('index.html'), Path('app/SpeakKing.ico'), Path('app/SpeakKing.png'))
                or (len(parts) == 2 and parts[0] == 'app' and relative.suffix in ('.js', '.css'))):
            storage = ROOT
            target = (storage / relative).resolve()
        elif len(parts) == 5 and parts[:2] == ('app', 'Projects'):
            asr = parts[2] == 'asr' and relative.name in ('index.html', 'video.mp4', 'video.webm', 'poster.jpg')
            tts = parts[2] == 'tts' and re.fullmatch(r'\d{4}-\d{2}-\d{2}', parts[3]) and re.fullmatch(r'[a-f0-9]{32}\.wav', relative.name)
            if not (asr or tts):
                return self.json(404, {'error': 'File not found.'})
            storage = projects_path(ROOT) / parts[2]
            if not storage.resolve().is_relative_to(app_home(ROOT).resolve()):
                return self.json(404, {'error': 'File not found.'})
            target = (storage / parts[3] / parts[4]).resolve()
        else:
            return self.json(404, {'error': 'File not found.'})
        if not target.is_relative_to(storage.resolve()) or not target.is_file():
            return self.json(404, {'error': 'File not found.'})
        self.file(target)

    def file(self, target):
        # Video seeking needs byte ranges, including for large files.
        with target.open('rb') as source:
            size = target.stat().st_size
            start, end = 0, size - 1
            value = self.headers.get('Range')
            if value:
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', value)
                if not match or not any(match.groups()) or not size:
                    return self.range_error(size)
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    start = max(0, size - int(last))
                if start > end or start >= size:
                    return self.range_error(size)
            length = end - start + 1
            self.send_response(206 if value else 200)
            self.send_header('Content-Type', mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(length))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if value:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            if self.command == 'HEAD':
                return
            source.seek(start)
            try:
                while length:
                    block = source.read(min(length, 1024 * 1024))
                    if not block:
                        break
                    self.wfile.write(block)
                    length -= len(block)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def export_project(self, folder):
        from project_export import open_export, write_zip

        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return self.json(403, {'error': 'Export a video from the local app.'})
        with ExitStack() as stack:
            try:
                projects = (projects_path(ROOT) / 'asr').resolve(strict=True)
                if not projects.is_relative_to(app_home(ROOT).resolve()):
                    raise ValueError('The video library must be inside the app folder.')
                export = stack.enter_context(open_export(projects, folder))
            except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
                return self.json(404, {'error': f'Could not export this video. {error}'})
            filename = quote(export[0] + '.zip', safe='')
            self.close_connection = True
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Disposition', f"attachment; filename=video.zip; filename*=UTF-8''{filename}")
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Connection', 'close')
            self.end_headers()
            if self.command != 'HEAD':
                try:
                    write_zip(self.wfile, *export)
                except OSError:
                    pass

    def range_error(self, size):
        self.send_response(416)
        self.send_header('Content-Range', f'bytes */{size}')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def reject_post(self, status, message):
        # On Windows an unread request body can reset the connection before the
        # browser receives the error. Drain only small, bounded requests.
        raw_length = self.headers.get('Content-Length', '')
        if re.fullmatch(r'[0-9]{1,4}', raw_length) and 0 < int(raw_length) <= 4096:
            timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(0.25)
                self.rfile.read(int(raw_length))
            except OSError:
                pass
            finally:
                self.connection.settimeout(timeout)
        return self.json(status, {'error': message})

    def do_POST(self):
        parsed = urlsplit(self.path)
        native_import = parsed.path in ('/api/create/move', '/api/create/read')
        authorized = self.headers.get('Origin') == self.server.origin
        if native_import:
            provided = self.headers.get('X-Speak-King-Import', '').encode('utf-8')
            authorized = bool(IMPORT_TOKEN and compare_digest(provided, IMPORT_TOKEN.encode('utf-8')))
        if not self.valid_host() or not authorized:
            return self.reject_post(403, 'Open Create from the local app homepage.')
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0:
                raise ValueError('Select a video or enter a link.')
            if parsed.path == '/api/storage/cleanup':
                if length > 65536:
                    raise ValueError('The cleanup request is too long.')
                selection = json.loads(self.rfile.read(length))
                if not isinstance(selection, dict):
                    raise ValueError('Select items to delete.')
                return self.json(200, self.server.cleanup(selection))
            if parsed.path == '/api/watch-progress':
                if length > 8192:
                    raise ValueError('The playback request is too long.')
                self.server.jobs.save_watch_progress(json.loads(self.rfile.read(length)))
                return self.json(200, {'saved': True})
            if parsed.path in ('/api/create/stop', '/api/create/dismiss'):
                if length > 4096:
                    raise ValueError('The task request is too long.')
                data = json.loads(self.rfile.read(length))
                job = self.server.jobs.video_action(data, dismiss=parsed.path.endswith('/dismiss'))
                return self.json(200, {'job': job})
            if parsed.path == '/api/transcripts/delete':
                if length > 4096:
                    raise ValueError('The deletion request is too long.')
                return self.json(200, delete_transcript(json.loads(self.rfile.read(length)), self.server.jobs))
            if parsed.path == '/api/projects/delete':
                if length > 4096:
                    raise ValueError('The project request is too long.')
                return self.json(200, delete_project(json.loads(self.rfile.read(length)), self.server.jobs))
            if parsed.path == '/api/audio/delete':
                if length > 4096:
                    raise ValueError('The audio deletion request is too long.')
                return self.json(200, delete_audio(json.loads(self.rfile.read(length)), self.server.jobs))
            if parsed.path in ('/api/resources/download', '/api/resources/remove'):
                if length > 4096:
                    raise ValueError('The resource request is too long.')
                data = json.loads(self.rfile.read(length))
                try:
                    if parsed.path.endswith('/remove'):
                        if data.get('confirmed') is not True:
                            raise ValueError('Confirm that you want to remove this pack.')
                        jobs = self.server.jobs
                        with jobs.lock:
                            if jobs.job and jobs.job['status'] in ('running', 'uploading'):
                                raise BusyError('Wait for the current task before removing a pack.')
                            model = jobs.session.snapshot().get('model')
                            if model == data.get('pack'):
                                jobs.session.unload()
                            self.server.resources.remove(data.get('pack'))
                    else:
                        self.server.resources.start(data.get('pack'))
                except BlockingIOError as error:
                    return self.json(409, {'error': str(error)})
                return self.json(202, self.server.resource_state())
            if parsed.path in ('/api/tts/load', '/api/tts/unload'):
                if length > 4096:
                    raise ValueError('The model request is too long.')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('Choose a model.')
                if parsed.path == '/api/tts/load':
                    with self.server.jobs.lock:
                        model = next((item for item in tts_library.model_options() if item['id'] == data.get('model')), None)
                        if not model or not model['available']:
                            raise ValueError('Choose an available model.')
                        self.server.jobs.reserve('Loading ' + model['name'], kind='tts_model')
                    self.server.jobs.update(model=model['id'])
                    self.server.jobs.start(model['id'])
                else:
                    self.server.jobs.reserve('Releasing voice model', kind='tts_unload')
                    self.server.jobs.start('')
                return self.json(202, {'job': self.server.jobs.snapshot(), 'session': self.server.jobs.session.snapshot()})
            if parsed.path == '/api/tts/reference-voices':
                if length > tts_library.MAX_REFERENCE_BYTES:
                    raise ValueError('Choose a WAV file under 16 MiB.')
                fields = parse_qs(parsed.query)
                audio = self.rfile.read(length)
                if len(audio) != length:
                    raise ValueError('The audio upload was interrupted. Try again.')
                voice = tts_library.add_reference_voice(fields.get('name', [''])[0],
                                                          fields.get('transcript', [''])[0], audio)
                return self.json(201, voice)
            if parsed.path == '/api/create/tts':
                if length > 65536:
                    raise ValueError('Use at most 10,000 characters per batch.')
                data = tts_library.validate_request(json.loads(self.rfile.read(length)))
                count = len(data['texts'])
                with self.server.jobs.lock:
                    model = next(item for item in tts_library.model_options() if item['id'] == data['model'])
                    if not model['available']:
                        raise ValueError(model['name'] + ' is not available on this computer.')
                    job = self.server.jobs.reserve(model['name'] + ' · ' + str(count) + (' sentence' if count == 1 else ' sentences'), kind='tts')
                self.server.jobs.update(model=data['model'], texts=data['texts'], voice_design=data.get('voice_design'),
                                        reference_voice=data.get('reference_voice'))
                request = self.server.jobs.directory / job['id'] / 'request.json'
                try:
                    tts_library.write_json(request, data)
                    self.server.jobs.start(request)
                except Exception as error:
                    self.server.jobs.update(status='error', message=str(error))
                    raise
                return self.json(202, {'job': self.server.jobs.snapshot(), 'session': self.server.jobs.session.snapshot()})
            if parsed.path == '/api/create/url':
                if length > 16384:
                    raise ValueError('The video link is too long.')
                data = json.loads(self.rfile.read(length))
                url = data.get('url', '').strip()
                address = urlsplit(url)
                if address.scheme not in ('http', 'https') or not address.hostname:
                    raise ValueError('Enter a valid HTTP or HTTPS video link.')
                with self.server.jobs.lock:
                    mode = video_mode(data.get('asr_mode'), 'url')
                    job = self.server.jobs.reserve(url, asr_mode=mode, language=video_language(data.get('language')),
                                                   hevc_tags=supported_hevc_tags(data.get('hevc_tags')),
                                                   webm_codecs=supported_webm(data.get('webm_codecs')))
                self.server.jobs.start(url)
                return self.json(202, {'job': job})
            if parsed.path == '/api/create/reference':
                if length > 4096:
                    raise ValueError('The reference request is too long.')
                folder = json.loads(self.rfile.read(length)).get('folder')
                if not isinstance(folder, str) or not folder or folder.startswith('.') or re.search(r'[\\/:]', folder):
                    raise ValueError('Choose a video from your library.')
                library = (projects_path(ROOT) / 'asr').resolve()
                project = library / folder
                transcript = project / 'transcript.json'
                if (project.resolve() != project or transcript.resolve() != transcript or
                        not transcript.is_file() or not (project / 'index.html').is_file()):
                    raise ValueError('The video is no longer in your library.')
                lesson = json.loads(transcript.read_text(encoding='utf-8-sig'))
                if lesson.get('finalized'):
                    raise ValueError('This lesson has already been finalized.')
                with self.server.jobs.lock:
                    if INSTALL_ROOT and not reference_available(INSTALL_ROOT):
                        raise ValueError('Download Cohere Transcribe 2.0 first.')
                    from workflow import find_ffmpeg
                    if find_ffmpeg() is None:
                        raise ValueError('Install the video tools before running the reference pass.')
                    self.server.jobs.reserve(lesson.get('title') or folder, kind='asr_reference')
                    self.server.jobs.update(lesson=folder)
                    self.server.jobs.start(transcript)
                return self.json(202, {'job': self.server.jobs.snapshot()})
            if native_import:
                if length > 65536:
                    raise ValueError('The video path is too long.')
                from workflow import local_source_stamp
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict) or not isinstance(data.get('path'), str):
                    raise ValueError('Choose a video file.')
                path = Path(data['path'])
                if parsed.path == '/api/create/read':
                    if not path.is_absolute() or not path.is_file():
                        raise ValueError('Select an audio or video file.')
                    with self.server.jobs.lock:
                        self.reserve_text(path.name, data.get('asr_mode'), data.get('language'),
                                          uploading=False, speaker_count=data.get('speaker_count'))
                        self.server.jobs.start(path)
                    return self.json(202, {'job': self.server.jobs.snapshot()})
                if not path.is_absolute() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                    raise ValueError('Choose a video file.')
                stamp = local_source_stamp(path)
                path = path.resolve(strict=True)
                if path.is_relative_to(projects_path(ROOT).resolve()):
                    raise ValueError('This video is already in the library.')
                with self.server.jobs.lock:
                    mode = video_mode(data.get('asr_mode'), 'video')
                    job = self.server.jobs.reserve(path.name, asr_mode=mode, language=video_language(data.get('language')),
                                                   hevc_tags=supported_hevc_tags(data.get('hevc_tags')),
                                                   webm_codecs=supported_webm(data.get('webm_codecs')))
                    self.server.jobs.start(path, source_stamp=stamp)
                return self.json(202, {'job': self.server.jobs.snapshot()})
            if parsed.path in ('/api/create/video', '/api/create/text'):
                text_only = parsed.path == '/api/create/text'
                query = parse_qs(parsed.query, keep_blank_values=True)
                name = query.get('name', ['video.mp4'])[0]
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')
                if not text_only:
                    name = name[:180]
                if not text_only and Path(name).suffix.lower() not in VIDEO_EXTENSIONS:
                    return self.reject_post(400, 'Choose a video file.')
                if length + 64 * 1024 * 1024 > shutil.disk_usage(self.server.jobs.directory).free:
                    raise ValueError('There is not enough free space for this file.')
                with self.server.jobs.lock:
                    try:
                        selection = query.get('asr_mode', [None])[0]
                        if text_only:
                            job = self.reserve_text(name, selection, query.get('language', ['auto'])[0], uploading=True,
                                                    speaker_count=query.get('speaker_count', [None])[0])
                        else:
                            mode = video_mode(selection, 'video')
                            job = self.server.jobs.reserve(name, uploading=True, asr_mode=mode,
                                                           language=video_language(query.get('language', [None])[0]),
                                                           hevc_tags=supported_hevc_tags(query.get('hevc_tags', [''])[0]),
                                                           webm_codecs=supported_webm(query.get('webm_codecs', [''])[0]))
                    except ValueError as error:
                        return self.reject_post(400, str(error))
                folder = self.server.jobs.directory / job['id']
                from workflow import folder_label
                stem = 'source' if text_only else folder_label(Path(name).stem)
                target = folder / (stem + Path(name).suffix.lower())
                stop_file = None if text_only else self.server.jobs.stop_file(job)
                try:
                    folder.mkdir()
                    with target.open('wb') as output:
                        remaining = length
                        while remaining:
                            if stop_file and stop_file.exists():
                                break
                            block = self.rfile.read(min(remaining, 1024 * 1024))
                            if not block:
                                raise ValueError('The upload was interrupted. Select the file again to retry.')
                            output.write(block)
                            remaining -= len(block)
                    with self.server.jobs.lock:
                        if stop_file and stop_file.exists():
                            self.server.jobs.finish_video_stop(job)
                        else:
                            self.server.jobs.start(target)
                except Exception as error:
                    with self.server.jobs.lock:
                        if stop_file and stop_file.exists():
                            self.server.jobs.finish_video_stop(job)
                        else:
                            target.unlink(missing_ok=True)
                            if folder.is_dir():
                                folder.rmdir()
                            self.server.jobs.update(status='error', message=str(error))
                            raise
                return self.json(202, {'job': self.server.jobs.snapshot()})
            return self.json(404, {'error': 'Unknown action.'})
        except BusyError as error:
            self.json(409, {'error': str(error)})
        except (ValueError, TypeError, AttributeError) as error:
            self.json(400, {'error': str(error)})
        except OSError as error:
            self.json(500, {'error': str(error)})


    def reserve_text(self, name, mode, language, *, uploading, speaker_count=None):
        if Path(name).suffix.lower() not in VIDEO_EXTENSIONS | AUDIO_EXTENSIONS:
            raise ValueError('Choose an audio or video file.')
        if mode not in ('nano', 'full') or language not in ('auto', 'vi', 'en'):
            raise ValueError('Choose a transcription model and language.')
        video_mode(mode, 'video')
        if speaker_count in (None, ''):
            speaker_count = None
        elif type(speaker_count) in (str, int) and str(speaker_count) in {str(n) for n in range(17)}:
            speaker_count = int(speaker_count)
        else:
            raise ValueError('Choose a speaker count from 1 to 16, Auto, or Off.')
        return self.server.jobs.reserve(name, uploading=uploading, kind='text', asr_mode=mode, language=language,
                                        speaker_count=speaker_count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--ready-file', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    origin = f'http://127.0.0.1:{args.port}'
    # Reopening the app reuses the same server and ongoing job.
    if args.ready_file is None:
        try:
            with urlopen(origin + '/api/health', timeout=2) as response:
                existing = json.load(response)
            if existing == {'app': APP_ID, 'root': str(app_home(ROOT))}:
                if not args.no_open:
                    webbrowser.open(origin + '/')
                return
        except (OSError, ValueError):
            pass
    jobs = Jobs()
    if INSTALL_ROOT and not catalog_path(ROOT).is_file():
        from workflow import refresh_library
        refresh_library()
    try:
        server = LocalServer(('127.0.0.1', args.port), jobs)
    except OSError:
        if args.ready_file is not None:
            server = LocalServer(('127.0.0.1', 0), jobs)
        else:
            # Another launch may have won the bind while we were checking.
            with urlopen(origin + '/api/health', timeout=2) as response:
                if json.load(response) != {'app': APP_ID, 'root': str(app_home(ROOT))}:
                    raise RuntimeError(f'Port {args.port} is already in use.') from None
            if not args.no_open:
                webbrowser.open(origin + '/')
            return
    if args.ready_file is not None:
        args.ready_file.write_text(server.origin, encoding='ascii')
    if not args.no_open:
        threading.Thread(target=lambda: webbrowser.open(server.origin + '/'), daemon=True).start()
    if MACOS and os.environ.get('SPEAK_KING_MAC_LAUNCHER') == str(os.getppid()) and os.getpgrp() == os.getpid():
        parent = os.getppid()

        def monitor_launcher():
            import signal
            while os.getppid() == parent:
                time.sleep(1)
            os.killpg(os.getpgrp(), signal.SIGTERM)

        threading.Thread(target=monitor_launcher, daemon=True).start()
    server.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        if os.name == 'nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(error), 'IELTS Speak King', 0x10)
        raise
