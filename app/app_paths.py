import os
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parent.parent
INSTALL_ROOT = Path(os.environ['SPEAK_KING_HOME']).resolve() if os.environ.get('SPEAK_KING_HOME') else None
RUNTIME_ROOT = Path(os.environ['SPEAK_KING_RUNTIME']).resolve() if os.environ.get('SPEAK_KING_RUNTIME') else None
RESOURCE_PACK = INSTALL_ROOT / 'Resource Pack' if INSTALL_ROOT else None
MODELS_ROOT = RESOURCE_PACK / 'Models' if RESOURCE_PACK else None
TOOLS_ROOT = RESOURCE_PACK / 'Tools' if RESOURCE_PACK else Path(r'D:\yt-dlp')
TTS_ROOT = MODELS_ROOT if MODELS_ROOT else Path(r'D:\AIs\TTS')
HIGGS_DIRECTORY = 'HiggsTTS'
WINDOWS = sys.platform == 'win32'
COHERE_MODELS = {'nano': 'Cohere-Transcribe-2.0-Nano', 'full': 'Cohere-Transcribe-2.0'}
WEBM_CODECS = tuple(f'{video}-{audio}' for video in ('vp8', 'vp9', 'av1') for audio in ('opus', 'vorbis'))
ASR_MODES = {'nano': 'nano', 'full': 'full', 'both': 'nano'}
ASR_MODELS_ROOT = MODELS_ROOT or Path(r'D:\AIs\ASR')
MACOS = sys.platform == 'darwin'
PYTHON_EXECUTABLE = Path('bin/python3') if MACOS else Path('python.exe')


def tool_name(name):
    return name if MACOS else name + '.exe'


def app_home(source=SOURCE_ROOT):
    return INSTALL_ROOT or source


def projects_path(source=SOURCE_ROOT):
    return INSTALL_ROOT / 'Projects' if INSTALL_ROOT else source / 'app' / 'Projects'


def state_path(source=SOURCE_ROOT):
    return projects_path(source) / '.state' if INSTALL_ROOT else source / 'app' / '.state'


def catalog_path(source=SOURCE_ROOT):
    return state_path(source) / 'catalog.js' if INSTALL_ROOT else source / 'app' / 'catalog.js'


def runtime_python(kind, fallback):
    if not RUNTIME_ROOT:
        return fallback
    root = INSTALL_ROOT / 'Runtime' if INSTALL_ROOT else RUNTIME_ROOT
    return root / kind / PYTHON_EXECUTABLE


def tts_python(key):
    if key == 'higgs':
        return RUNTIME_ROOT / 'core' / PYTHON_EXECUTABLE if RUNTIME_ROOT else Path(sys.executable)
    is_chatterbox = key == 'chatterbox'
    directory = 'Chatterbox' if is_chatterbox else 'QwenTTS'
    return runtime_python('chatterbox' if is_chatterbox else 'qwen',
                          Path(r'D:\AIs\TTS') / directory / '.venv' / 'Scripts' / 'python.exe')
