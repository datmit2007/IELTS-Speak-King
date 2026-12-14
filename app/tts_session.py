"""Own one reusable local TTS worker; no model is imported into the web server."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from app_paths import projects_path, tts_python
from tts_library import ROOT, TTS_ROOT, MODELS

EVENT_PREFIX = '__TTS_SESSION__'


class TTSSession:
    def __init__(self, state_dir):
        self.directory = Path(state_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.operation = threading.RLock()
        self.process = None
        self.events = queue.Queue()
        self.worker_pid = None
        self.worker_handle = None
        self.state = dict(status='unloaded', model=None, model_name=None, pid=None,
                          message='No voice model is loaded.')

    def _update(self, **changes):
        with self.lock:
            self.state.update(changes)

    def snapshot(self):
        with self.lock:
            if self.process and self.process.poll() is not None and self.state['status'] not in ('unloaded', 'unloading', 'error'):
                self.state.update(status='error', pid=None, message='The voice model stopped. Generate again to reload it.')
            return dict(self.state)

    def _command(self, model):
        return [str(tts_python(model)), '-B', '-u',
                str(ROOT / 'app' / 'tts_worker.py'), '--session', model,
                '--projects', str(projects_path(ROOT) / 'tts'), '--parent-pid', str(os.getpid())]

    def _read(self, process, events):
        try:
            for line in process.stdout:
                line = line.rstrip('\r\n')
                if line.startswith(EVENT_PREFIX):
                    try:
                        event = json.loads(line[len(EVENT_PREFIX):])
                        if not isinstance(event, dict):
                            raise ValueError('Invalid worker event.')
                    except ValueError as error:
                        event = dict(event='error', message=str(error))
                    if event.get('event') == 'started':
                        with self.lock:
                            if self.process is process:
                                self.worker_pid = event.get('pid')
                                self.state['pid'] = self.worker_pid
                                if os.name == 'nt' and self.worker_pid and self.worker_pid != process.pid:
                                    self.worker_handle = self._windows_kernel().OpenProcess(0x00100001, False, self.worker_pid)
                    events.put(event)
                elif line.strip():
                    events.put(dict(event='log', line=line))
        except (OSError, ValueError):
            pass
        finally:
            events.put(dict(event='exited'))

    @staticmethod
    def _windows_kernel():
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        return kernel

    def _send(self, command):
        if not self.process or self.process.poll() is not None:
            raise RuntimeError('The voice model is no longer running.')
        self.process.stdin.write(json.dumps(command, ensure_ascii=False) + '\n')
        self.process.stdin.flush()

    def _await(self, target, on_line, timeout=None):
        started = time.monotonic()
        while True:
            if timeout is not None and time.monotonic() - started > timeout:
                raise RuntimeError('The voice model did not finish loading. Try loading it again.')
            try:
                event = self.events.get(timeout=.25)
            except queue.Empty:
                if self.process is None or self.process.poll() is not None:
                    raise RuntimeError('The voice model stopped unexpectedly. Generate again to reload it.')
                continue
            name = event.get('event')
            if name == 'log':
                on_line(event['line'])
            elif name in ('started', 'ready'):
                if event.get('pid'):
                    self.worker_pid = event['pid']
                    self._update(pid=self.worker_pid)
                if name == target:
                    return event
            elif name == 'audio':
                on_line('Audio: ' + event['path'])
            elif name == 'error':
                raise RuntimeError(event.get('message') or 'The voice model could not finish this request.')
            elif name == 'exited':
                raise RuntimeError('The voice model stopped unexpectedly. Generate again to reload it.')
            elif name == target:
                return event

    def _start(self, model, on_line):
        label = MODELS[model][0]
        self._update(status='loading', model=model, model_name=label, pid=None, message='Loading ' + label + '…')
        on_line('[TTS] Loading ' + label + '…')
        events = queue.Queue()
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
                   HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
        process = subprocess.Popen(self._command(model), cwd=ROOT if model == 'higgs' else TTS_ROOT, env=env,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding='utf-8', errors='replace', bufsize=1,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        with self.lock:
            self.process = process
            self.events = events
            self.worker_pid = None
            self.state['pid'] = process.pid
        threading.Thread(target=self._read, args=(process, events), daemon=True).start()
        self._await('ready', on_line, timeout=600)
        self._update(status='ready', message=label + ' is loaded and ready.')

    def load(self, model, on_line=lambda line: None):
        if model not in MODELS:
            raise ValueError('Choose a valid voice model.')
        with self.operation:
            state = self.snapshot()
            if state['model'] == model and state['status'] == 'ready':
                return self.snapshot()
            self.unload()
            try:
                self._start(model, on_line)
            except Exception as error:
                self._stop()
                self._update(status='error', pid=None, message=str(error))
                raise
            return self.snapshot()

    def generate(self, request_path, on_line=lambda line: None):
        request_path = Path(request_path).resolve(strict=True)
        data = json.loads(request_path.read_text(encoding='utf-8'))
        with self.operation:
            try:
                self.load(data['model'], on_line)
                self._update(status='generating', message='Generating speech…')
                on_line('[TTS] Generating ' + str(len(data['texts'])) + ' sentence(s)…')
                self._send(dict(action='generate', request=str(request_path)))
                event = self._await('complete', on_line)
                if event.get('count') != len(data['texts']):
                    raise RuntimeError('The voice model did not produce every requested sentence.')
                self._update(status='ready', message=MODELS[data['model']][0] + ' is loaded and ready.')
                on_line('[TTS] Complete: ' + str(event['count']) + ' audio files.')
            except Exception as error:
                self._stop()
                self._update(status='error', pid=None, message=str(error))
                raise
        return self.snapshot()

    def _stop(self):
        process = self.process
        if not process:
            return
        if process.poll() is None:
            try:
                self._send(dict(action='unload'))
            except (OSError, ValueError, RuntimeError):
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if self.worker_handle:
                    kernel = self._windows_kernel()
                    kernel.TerminateProcess(self.worker_handle, 1)
                    kernel.WaitForSingleObject(self.worker_handle, 5000)
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
        # Keep the actual worker's handle, rather than opening a possibly reused PID.
        # A virtualenv launcher exiting alone must not leave a loaded CUDA child behind.
        if self.worker_handle:
            kernel = self._windows_kernel()
            try:
                if kernel.WaitForSingleObject(self.worker_handle, 1000) == 0x102:
                    kernel.TerminateProcess(self.worker_handle, 1)
                    if kernel.WaitForSingleObject(self.worker_handle, 5000) == 0x102:
                        raise RuntimeError('The voice model did not exit; another model cannot be loaded yet.')
            finally:
                kernel.CloseHandle(self.worker_handle)
                self.worker_handle = None
        for stream in (process.stdin, process.stdout):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass
        with self.lock:
            if self.process is process:
                self.process = None
                self.worker_pid = None

    def unload(self):
        with self.operation:
            if self.process:
                self._update(status='unloading', message='Releasing the voice model…')
            self._stop()
            self._update(status='unloaded', model=None, model_name=None, pid=None,
                         message='No voice model is loaded.')
            return self.snapshot()

    close = unload
