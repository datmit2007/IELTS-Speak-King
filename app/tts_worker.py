"""Use the original TTS worker with optional persistent browser sessions."""
import builtins
import importlib.util
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

from tts_library import DEFAULT_REFERENCE, MODELS, SHADOWING_SCRIPT, TTS_ROOT

EVENT_PREFIX = '__TTS_SESSION__'


def load_shadowing(voice_settings=None):
    spec = importlib.util.spec_from_file_location('local_shadowing', SHADOWING_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if voice_settings:
        settings = json.loads(voice_settings.read_text(encoding='utf-8'))
        # Override this worker's in-memory settings only; the original TTS config stays untouched.
        module.load_voice_design_settings = lambda: dict(settings)
    return module


def configure_qwen_cache():
    os.environ['HF_HOME'] = str(TTS_ROOT / 'QwenTTS' / 'hf-cache')
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    from huggingface_hub import snapshot_download
    from qwen_tts import Qwen3TTSModel

    original = Qwen3TTSModel.from_pretrained

    def from_local_cache(cls, name, **options):
        if not Path(name).is_dir():
            name = snapshot_download(name, cache_dir=str(TTS_ROOT / 'QwenTTS' / 'hf-cache' / 'hub'), local_files_only=True)
        # The original library passes this path to both the model and processor.
        # Using a directory also avoids a tokenizer model_info request in offline mode.
        return original(name, **options)

    Qwen3TTSModel.from_pretrained = classmethod(from_local_cache)


def emit(event, **values):
    # A leading newline keeps events separate from library progress bars.
    print('\n' + EVENT_PREFIX + json.dumps(dict(event=event, **values), ensure_ascii=False), flush=True)


def watch_parent(parent_pid):
    """Exit the model process if its owning local server disappears."""
    if not parent_pid:
        return
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, parent_pid)
        if not handle:
            os._exit(0)
        try:
            while kernel.WaitForSingleObject(handle, 1000) == 0x102:
                pass
        finally:
            kernel.CloseHandle(handle)
        os._exit(0)
    while True:
        try:
            os.kill(parent_pid, 0)
        except OSError:
            os._exit(0)
        time.sleep(1)


def run_session(key, projects):
    """Bridge JSON batches to the original model's existing interactive loop."""
    from tts_library import default_voice_design, read_reference_voice, validate_request, validate_voice_design
    from tts_workflow import commit_audio

    module = load_shadowing()
    current = None
    first_prompt = True
    active_settings = default_voice_design() if key == 'qwen3_design' else None
    module.load_voice_design_settings = lambda: dict(active_settings)
    module.select_voice_design_settings = lambda previous: dict(active_settings)
    module.selected_reference_id = lambda: current['reference']['id'] if current and current['reference'] else DEFAULT_REFERENCE
    original_save = module.save_audio
    original_input = builtins.input

    def next_text(prompt=''):
        nonlocal current, first_prompt, active_settings
        if first_prompt:
            first_prompt = False
            emit('ready', pid=os.getpid())
        while True:
            if current:
                if current['configure']:
                    current['configure'] = False
                    return '/config'
                if current['index'] < len(current['texts']):
                    return current['texts'][current['index']]
                count = current['index']
                scratch = current['scratch']
                current = None
                shutil.rmtree(scratch)
                emit('complete', count=count)
            line = sys.stdin.readline()
            if not line:
                return '/exit'
            try:
                command = json.loads(line)
                if command.get('action') == 'unload':
                    return '/exit'
                if command.get('action') != 'generate':
                    raise ValueError('Unknown session action.')
                request = Path(command['request']).resolve(strict=True)
                data = json.loads(request.read_text(encoding='utf-8'))
                # Requests are normalized by the server; validate again at the process boundary.
                validated = validate_request(dict(data, text='\n'.join(data['texts'])))
                if validated['model'] != key:
                    raise ValueError('The request does not match the loaded model.')
                settings = validate_voice_design(validated['voice_design']) if key == 'qwen3_design' else None
                if settings:
                    active_settings = settings
                reference = read_reference_voice(validated.get('reference_voice', DEFAULT_REFERENCE)) if key != 'qwen3_design' else None
                scratch = request.parent / 'generated'
                scratch.mkdir(exist_ok=False)
                current = dict(texts=validated['texts'], index=0, settings=settings, reference=reference,
                               scratch=scratch, configure=key == 'qwen3_design')
            except (OSError, ValueError, KeyError, TypeError) as error:
                emit('error', message=str(error))

    def save_audio(output_root, label, samples, sample_rate):
        if not current or current['index'] >= len(current['texts']):
            raise RuntimeError('The model produced unexpected audio.')
        source = original_save(current['scratch'], label, samples, sample_rate)
        entry = commit_audio(source, current['texts'][current['index']], key, projects, current['settings'],
                             current['reference'])
        current['index'] += 1
        emit('audio', path=str(entry))
        return entry.with_suffix('.wav')

    module.save_audio = save_audio
    builtins.input = next_text
    try:
        result = module.run_worker(key, projects)
        if current or result:
            raise RuntimeError(f'The voice model stopped before completing the batch (exit {result}).')
        return result
    finally:
        builtins.input = original_input
        if current:
            scratch = current['scratch']
            if scratch.name == 'generated':
                shutil.rmtree(scratch, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--voice-settings', type=Path)
    parser.add_argument('--worker', choices=MODELS)
    parser.add_argument('--session', choices=MODELS)
    parser.add_argument('--projects', type=Path)
    parser.add_argument('--parent-pid', type=int)
    args, remaining = parser.parse_known_args()
    if args.session:
        emit('started', pid=os.getpid())
        threading.Thread(target=watch_parent, args=(args.parent_pid,), daemon=True).start()
    if args.session:
        try:
            if args.session in ('qwen3', 'qwen3_design'):
                configure_qwen_cache()
            return run_session(args.session, args.projects.resolve())
        except Exception as error:
            emit('error', message=str(error))
            raise
    if args.worker in ('qwen3', 'qwen3_design') or args.worker is None:
        configure_qwen_cache()
    module = load_shadowing(args.voice_settings)
    if args.worker:
        remaining[:0] = ['--worker', args.worker]
    previous = sys.argv
    try:
        sys.argv = [str(SHADOWING_SCRIPT), *remaining]
        return module.main()
    finally:
        sys.argv = previous


if __name__ == '__main__':
    raise SystemExit(main())
