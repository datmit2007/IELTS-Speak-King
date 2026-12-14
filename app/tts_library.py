"""TTS metadata and validation; importing this module never loads a model."""
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import tempfile
import uuid
import wave

from app_paths import HIGGS_DIRECTORY, INSTALL_ROOT, MACOS, SOURCE_ROOT, TTS_ROOT, WINDOWS, app_home, projects_path, tts_python
from resources import COMPONENTS, MODEL_ROOT, component_ready, installed_component

ROOT = SOURCE_ROOT
SHADOWING_SCRIPT = ROOT / 'app' / 'shadowing.py'
REFERENCE_ROOT = projects_path(ROOT) / 'voices'
DEFAULT_REFERENCE = 'chatgpt'
MAX_REFERENCE_BYTES = 16 * 1024 * 1024
LOCAL_TIME = timezone(timedelta(hours=7))
MODELS = {
    'chatterbox': ('Chatterbox', 'Chatterbox'),
    'qwen3': ('Qwen3', 'QwenTTS'),
    'qwen3_design': ('Qwen3 VoiceDesign', 'QwenTTS'),
    **({'higgs': ('Higgs', HIGGS_DIRECTORY)} if WINDOWS or MACOS else {}),
}
VOICE_PRESETS = {
    'Natural': 'A young adult male voice with a warm, clear tone and a standard American English accent. Speak naturally, like a relaxed conversation with a friend.',
    'Slow shadowing': 'A young adult male voice with a warm, clear tone and a standard American English accent. Speak slowly and clearly for an English learner to shadow. Use a relaxed, conversational delivery with natural intonation and gentle pauses between phrases. Keep the pronunciation connected and natural.',
    'Young American female': 'A young American female voice with a bright, clear tone. Speak casually with a youthful, friendly energy, like chatting with a friend. Use a natural conversational pace and relaxed intonation.',
}


def validate_voice_design(settings):
    if not isinstance(settings, dict):
        raise ValueError('Choose a voice preset or enter a custom voice description.')
    preset = settings.get('preset')
    if isinstance(preset, str) and preset in VOICE_PRESETS:
        return dict(preset=preset, instruction=VOICE_PRESETS[preset])
    if preset != 'Custom':
        raise ValueError('Choose a valid voice preset.')
    instruction = settings.get('instruction')
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError('Describe the custom voice before generating audio.')
    if len(instruction) > 2000 or '\x00' in instruction:
        raise ValueError('Use a voice description of up to 2,000 characters.')
    return dict(preset='Custom', instruction=instruction.strip())


def default_voice_design():
    try:
        data = json.loads((TTS_ROOT / 'QwenTTS' / 'voice_design.json').read_text(encoding='utf-8'))
        return validate_voice_design(data)
    except (OSError, ValueError, TypeError):
        return validate_voice_design({'preset':'Slow shadowing'})


def voice_design_options():
    return dict(presets=[dict(name=name, instruction=instruction) for name, instruction in VOICE_PRESETS.items()],
                default=default_voice_design())


def model_options():
    options = []
    for key, (label, _) in MODELS.items():
        if key == 'higgs':
            available = (installed_component(app_home(), key)
                         and installed_component(app_home(), key + '-runtime'))
        else:
            available = ((key == 'chatterbox' or not INSTALL_ROOT or installed_component(INSTALL_ROOT, 'qwen-runtime'))
                         and component_ready(key, TTS_ROOT / COMPONENTS[key][0].relative_to(MODEL_ROOT)))
        model = dict(id=key, name=label, available=available and tts_python(key).is_file() and SHADOWING_SCRIPT.is_file())
        if key == 'higgs':
            model['requires_reference_transcript'] = True
        options.append(model)
    return options


def read_reference_voice(voice_id):
    if not isinstance(voice_id, str) or not re.fullmatch(r'chatgpt|[a-f0-9]{32}', voice_id):
        raise ValueError('Choose an available reference voice.')
    folder = REFERENCE_ROOT / voice_id
    audio = folder / 'reference.wav'
    try:
        data = json.loads((folder / 'voice.json').read_text(encoding='utf-8'))
        if audio.is_file() and isinstance(data['name'], str) and data['name'].strip() and isinstance(data['transcript'], str):
            return dict(id=voice_id, name=data['name'], transcript=data['transcript'], audio=audio)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise ValueError('Choose an available reference voice.')


def reference_voice_options():
    voices = []
    for metadata in REFERENCE_ROOT.glob('*/voice.json'):
        try:
            voice = read_reference_voice(metadata.parent.name)
        except ValueError:
            continue
        voices.append(dict(id=voice['id'], name=voice['name'], has_transcript=bool(voice['transcript'].strip())))
    return sorted(voices, key=lambda voice: (voice['id'] != DEFAULT_REFERENCE, voice['name'].casefold(), voice['id']))


def add_reference_voice(name, transcript, audio):
    name = name.strip()
    transcript = transcript.strip()
    if not name or len(name) > 80 or any(ord(char) < 32 for char in name):
        raise ValueError('Enter a voice name of up to 80 characters.')
    if len(transcript) > 2000 or '\x00' in transcript:
        raise ValueError('Use up to 2,000 characters for the recording transcript.')
    if not audio or len(audio) > MAX_REFERENCE_BYTES:
        raise ValueError('Choose a WAV file under 16 MiB.')
    try:
        with wave.open(io.BytesIO(audio), 'rb') as recording:
            frames = recording.getnframes()
            duration = frames / recording.getframerate()
            frame_size = recording.getnchannels() * recording.getsampwidth()
            if not 1 <= duration <= 60 or recording.getnchannels() not in (1, 2):
                raise ValueError('Choose a mono or stereo WAV between 1 and 60 seconds.')
            if len(recording.readframes(frames)) != frames * frame_size:
                raise ValueError('The WAV recording is incomplete.')
    except (wave.Error, EOFError, ZeroDivisionError) as error:
        raise ValueError('Choose a valid PCM WAV recording.') from error

    identity = uuid.uuid4().hex
    REFERENCE_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.upload-', dir=REFERENCE_ROOT) as staging:
        folder = Path(staging) / 'voice'
        folder.mkdir()
        (folder / 'reference.wav').write_bytes(audio)
        write_json(folder / 'voice.json', dict(name=name, transcript=transcript))
        folder.rename(REFERENCE_ROOT / identity)
    return dict(id=identity, name=name, has_transcript=bool(transcript))


def validate_request(data):
    key = data.get('model') if isinstance(data, dict) else None
    if not isinstance(key, str) or key not in MODELS:
        raise ValueError('Choose a voice model.')
    text = data.get('text')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Enter at least one sentence.')
    if len(text) > 10000:
        raise ValueError('Use at most 10,000 characters per batch.')
    texts = [line.strip() for line in text.splitlines() if line.strip()]
    if len(texts) > 20 or any(len(line) > 2000 for line in texts):
        raise ValueError('Use at most 20 lines, with up to 2,000 characters per line.')
    if any(line.startswith('/') for line in texts) or '\x00' in text:
        raise ValueError('Enter speech text, without console commands beginning with /.')
    result = dict(model=key, texts=texts)
    if key == 'qwen3_design':
        result['voice_design'] = validate_voice_design(data['voice_design']) if 'voice_design' in data else default_voice_design()
    elif 'reference_voice' in data or key == 'higgs':
        voice = read_reference_voice(data.get('reference_voice', DEFAULT_REFERENCE))
        if key == 'higgs' and not voice['transcript'].strip():
            raise ValueError('Higgs needs the words spoken in the reference recording.')
        result['reference_voice'] = voice['id']
    return result


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_entry(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('schema') != 'english-listening/tts/1' or data.get('id') != path.stem
            or not re.fullmatch(r'[a-f0-9]{32}', path.stem)
            or data.get('date') != path.parent.name or data.get('media') != path.stem + '.wav'
            or not path.with_suffix('.wav').is_file()):
        raise ValueError('Invalid audio entry.')
    if (not isinstance(data.get('model'), str) or not data['model'].strip()
            or not isinstance(data.get('model_name'), str) or not data['model_name'].strip()
            or not isinstance(data.get('text'), str) or not data['text'].strip()
            or not isinstance(data.get('duration_ms'), (int, float)) or data['duration_ms'] <= 0):
        raise ValueError('Incomplete audio metadata.')
    datetime.fromisoformat(data['created_at'])
    return data


def entries(projects, day):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise ValueError('Choose an audio date.')
    datetime.strptime(day, '%Y-%m-%d')
    result = []
    for path in (projects / day).glob('*.json'):
        try:
            data = read_entry(path)
            data['url'] = '/app/Projects/tts/' + day + '/' + data['media']
            result.append(data)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(result, key=lambda item: (item['created_at'], item['id']), reverse=True)


def days(projects):
    result = []
    if projects.is_dir():
        for folder in projects.iterdir():
            if folder.is_dir() and re.fullmatch(r'\d{4}-\d{2}-\d{2}', folder.name):
                items = entries(projects, folder.name)
                if items:
                    result.append(dict(date=folder.name, count=len(items),
                                       models=sorted({item['model_name'] for item in items}), preview=items[0]['text']))
    return sorted(result, key=lambda item: item['date'], reverse=True)
