"""Run the existing local TTS worker and commit text/audio pairs to this app."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import wave

from app_paths import projects_path, tts_python
from tts_library import (ROOT, TTS_ROOT, SHADOWING_SCRIPT, MODELS, LOCAL_TIME, DEFAULT_REFERENCE,
                         write_json, default_voice_design, read_reference_voice, validate_voice_design)


def commit_audio(source, text, key, projects, settings=None, reference=None):
    """Commit one existing worker WAV and the exact text/voice used to make it."""
    with wave.open(str(source), 'rb') as audio:
        rate = audio.getframerate()
        duration = round(audio.getnframes() * 1000 / rate)
    now = datetime.now(LOCAL_TIME)
    day = now.strftime('%Y-%m-%d')
    identity = uuid.uuid4().hex
    folder = projects / day
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / (identity + '.wav')
    source.replace(destination)
    metadata = dict(schema='english-listening/tts/1', id=identity, date=day,
                    created_at=now.isoformat(), text=text, model=key, model_name=MODELS[key][0],
                    media=destination.name, duration_ms=duration, sample_rate=rate)
    if settings:
        metadata['voice_design'] = dict(settings)
    if reference:
        metadata['reference_voice'] = dict(id=reference['id'], name=reference['name'])
    entry = destination.with_suffix('.json')
    write_json(entry, metadata)
    return entry


def generate(request, projects=None):
    data = json.loads(request.read_text(encoding='utf-8'))
    key = data['model']
    label, _ = MODELS[key]
    texts = data['texts']
    projects = projects or projects_path(ROOT) / 'tts'
    scratch = request.parent / 'generated'
    worker = SHADOWING_SCRIPT if key == 'chatterbox' else ROOT / 'app' / 'tts_worker.py'
    command = [str(tts_python(key)), '-B', '-u',
               str(worker), '--worker', key, '--output-root', str(scratch)]
    settings = {}
    reference = None
    if key == 'qwen3_design':
        settings = validate_voice_design(data['voice_design']) if 'voice_design' in data else default_voice_design()
        voice_path = request.parent / 'voice-design.json'
        write_json(voice_path, settings)
        command[4:4] = ['--voice-settings', str(voice_path)]
    elif 'reference_voice' in data or key == 'higgs':
        reference = read_reference_voice(data.get('reference_voice', DEFAULT_REFERENCE))
        command[4:4] = ['--reference-voice', reference['id']]
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
               HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    scratch.mkdir(exist_ok=False)
    completed = 0
    input_path = request.parent / 'speech-input.txt'
    input_path.write_text('\n'.join(texts) + '\n/exit\n', encoding='utf-8')
    print(f'[TTS] Loading {label}…', flush=True)
    try:
        with input_path.open('r', encoding='utf-8') as speech, subprocess.Popen(command, cwd=ROOT if key == 'higgs' else TTS_ROOT, env=env, stdin=speech,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            for line in process.stdout:
                print(line.rstrip(), flush=True)
                if 'Generating...' in line:
                    print(f'[TTS] Generating {completed + 1}/{len(texts)}…', flush=True)
                if not line.strip().startswith('Saved: '):
                    continue
                source = Path(line.strip()[7:]).resolve()
                if not source.is_relative_to(scratch.resolve()) or source.suffix != '.wav' or not source.is_file():
                    raise ValueError('TTS returned an unexpected audio path.')
                if completed >= len(texts):
                    raise ValueError('TTS returned more audio files than requested.')
                entry = commit_audio(source, texts[completed], key, projects, settings, reference)
                completed += 1
                print(f'Audio: {entry}', flush=True)
            status = process.wait()
        if status or completed != len(texts):
            raise RuntimeError(f'{label} stopped after {completed}/{len(texts)} audio files (exit {status}).')
        print(f'[TTS] Complete: {completed} audio files.', flush=True)
    finally:
        input_path.unlink(missing_ok=True)
        # This is only the adapter's private temporary output, never a model/cache directory.
        if scratch.resolve().parent == request.resolve().parent:
            shutil.rmtree(scratch)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path)
    args = parser.parse_args()
    try:
        generate(args.request.resolve(strict=True))
    except Exception as error:
        raise SystemExit(f'Error: {error}') from error
