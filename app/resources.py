"""Installed resource checks and downloads for desktop packs."""

from functools import lru_cache
from hashlib import file_digest, sha256
from http.client import HTTPException
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
from tarfile import TarError, open as open_tar
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

if __package__:
    from .app_paths import COHERE_MODELS, HIGGS_DIRECTORY, MACOS, PYTHON_EXECUTABLE, WINDOWS, tool_name
else:
    from app_paths import COHERE_MODELS, HIGGS_DIRECTORY, MACOS, PYTHON_EXECUTABLE, WINDOWS, tool_name


MODEL_ROOT = Path('Resource Pack/Models')
TOOLS_ROOT = Path('Resource Pack/Tools')
QWEN_HUB = MODEL_ROOT / 'QwenTTS/hf-cache/hub'
COHERE_FILES = ('config.json', 'generation_config.json', 'model.safetensors', 'processor_config.json',
                'chat_template.jinja', 'special_tokens_map.json', 'tokenizer_config.json', 'tokenizer.json',
                'alignment_tokenizer/tokenizer_config.json', 'alignment_tokenizer/tokenizer.json')
COHERE_RUNTIME_FILES = ('torch/__init__.py', 'torchaudio/functional/_alignment.py', 'soundfile.py',
                        'transformers/models/cohere_asr_v2/processing_cohere_asr_v2.py')
TOOL_FILES = tuple(tool_name(name) for name in ('ffmpeg', 'ffprobe', 'yt-dlp', 'deno'))
QWEN_FILES = ('config.json', 'generation_config.json', 'model.safetensors', 'preprocessor_config.json',
              'tokenizer_config.json', 'vocab.json', 'merges.txt', 'speech_tokenizer/config.json',
              'speech_tokenizer/configuration.json', 'speech_tokenizer/model.safetensors',
              'speech_tokenizer/preprocessor_config.json')

SHARED_MODEL_DOWNLOADS = ('cohere-nano', 'cohere', 'chatterbox', 'qwen3', 'qwen3_design', 'higgs')
HIGGS_METAL_LIBRARY = 'libaudiocpp.0.1.0.dylib'

# The archive for each component contains files relative to its destination.
COMPONENTS = {
    'cohere-nano': (MODEL_ROOT / COHERE_MODELS['nano'], COHERE_FILES, False),
    'cohere': (MODEL_ROOT / COHERE_MODELS['full'], COHERE_FILES, False),
    'cohere-runtime': (Path('Runtime/cohere'), ('python.exe', 'python312.dll',
                       *(f'Lib/site-packages/{file}' for file in COHERE_RUNTIME_FILES)), False),
    'tools': (TOOLS_ROOT, TOOL_FILES, False),
    'chatterbox': (MODEL_ROOT / 'Chatterbox/hf-cache/hub/models--ResembleAI--chatterbox',
                    ('conds.pt', 's3gen.safetensors', 't3_cfg.safetensors', 'tokenizer.json', 've.safetensors'), True),
    'chatterbox-runtime': (Path('Runtime/chatterbox'), ('python.exe', 'python311.dll',
                            'Lib/site-packages/chatterbox/tts.py'), False),
    'qwen-runtime': (Path('Runtime/qwen'), ('python.exe', 'python312.dll',
                     'Lib/site-packages/qwen_tts/__init__.py'), False),
    'qwen3': (QWEN_HUB / 'models--Qwen--Qwen3-TTS-12Hz-1.7B-Base', QWEN_FILES, True),
    'qwen3_design': (QWEN_HUB / 'models--Qwen--Qwen3-TTS-12Hz-1.7B-VoiceDesign', QWEN_FILES, True),
}
if WINDOWS or MACOS:
    COMPONENTS['higgs'] = (MODEL_ROOT / HIGGS_DIRECTORY,
                           ('q4_k_m.gguf', 'config.json', 'tokenizer.json', 'tokenizer_config.json',
                            'chat_template.jinja', 'higgs_audio_v2_tokenizer_config.json'), False)
if WINDOWS:
    COMPONENTS['higgs-runtime'] = (Path('Runtime/higgs'),
                                   ('audiocpp_engine.dll', 'cublas64_13.dll', 'cublasLt64_13.dll',
                                    'MSVCP140.dll', 'VCOMP140.DLL', 'VCRUNTIME140.dll', 'VCRUNTIME140_1.dll'), False)
elif MACOS:
    COMPONENTS['higgs-runtime'] = (Path('Runtime/higgs'), (HIGGS_METAL_LIBRARY,), False)
PACKS = {
    'default': ('Cohere Transcribe 2.0 Nano', 'Create the first transcript. Includes yt-dlp, FFmpeg and Deno.',
                ('cohere-nano', 'tools', 'cohere-runtime')),
    'chatterbox': ('Chatterbox', 'Create audio using a reference voice.', ('chatterbox', 'chatterbox-runtime')),
    'reference': ('Cohere Transcribe 2.0', 'Create a primary transcript or a separate comparison. Includes video tools.',
                  ('cohere', 'tools', 'cohere-runtime')),
    'qwen3': ('Qwen3 · Reference voice', 'Create audio from a WAV reference. Requires NVIDIA CUDA.',
              ('qwen3', 'qwen-runtime')),
    'qwen3_design': ('Qwen3 · VoiceDesign', 'Create a voice from a description. Requires NVIDIA CUDA.',
                     ('qwen3_design', 'qwen-runtime')),
}
if WINDOWS or MACOS:
    speaker_libs = (
        ('_sherpa_onnx.cpython-312-darwin.so', 'libonnxruntime.dylib', 'libsherpa-onnx-c-api.dylib')
        if MACOS else ('_sherpa_onnx.cp312-win_amd64.pyd', 'onnxruntime.dll', 'sherpa-onnx-c-api.dll'))
    COMPONENTS['speakers'] = (MODEL_ROOT / 'Pyannote', (
        'model.onnx', 'titanet.onnx', 'lib/sherpa_onnx/__init__.py',
        *(f'lib/sherpa_onnx/lib/{name}' for name in speaker_libs)), False)
    PACKS['speakers'] = ('Speaker breaks · Pyannote',
                         'Optional for Text only. Starts a new paragraph with a speaker label when the speaker changes. Requires either Cohere model.',
                         ('speakers',))
if WINDOWS:
    PACKS['higgs'] = ('Higgs', 'Create audio from a WAV reference and its transcript. Requires NVIDIA CUDA.',
                     ('higgs', 'higgs-runtime'))
CUDA_PACKS = ('qwen3', 'qwen3_design', 'higgs')
SHARED_COMPONENTS = {
    'default': ('cohere', {'cohere-runtime', 'tools'}),
    'reference': ('cohere-nano', {'cohere-runtime', 'tools'}),
    'qwen3': ('qwen3_design', {'qwen-runtime'}),
    'qwen3_design': ('qwen3', {'qwen-runtime'}),
}
BUSY_STATES = ('downloading', 'installing', 'removing')

if MACOS:
    PACKS['higgs'] = ('Higgs', 'Create audio from a WAV reference and its transcript. Runs on Apple Metal.',
                     ('higgs', 'higgs-runtime'))
    for key, files in (('cohere-runtime', COHERE_RUNTIME_FILES),
                       # Perth imports pkg_resources to locate its watermark model.
                       ('chatterbox-runtime', ('chatterbox/tts.py', 'pkg_resources/__init__.py')),
                       ('qwen-runtime', ('qwen_tts/__init__.py',))):
        root, _, _ = COMPONENTS[key]
        COMPONENTS[key] = (root, ('bin/python3', *(f'lib/python3.12/site-packages/{file}' for file in files)), False)
    for key in ('qwen3', 'qwen3_design'):
        name, description, components = PACKS[key]
        PACKS[key] = (name, description.replace('Requires NVIDIA CUDA.', 'Runs on CPU on this Mac.'), components)
    CUDA_PACKS = ()


def has_files(root, files):
    try:
        return all((root / name).is_file() and (root / name).stat().st_size for name in files)
    except OSError:
        return False


FFMPEG = tool_name('ffmpeg')
DEFAULT_INDEX = Path(__file__).with_name('resource-downloads-macos.json' if MACOS else 'resource-downloads.json')


def ffmpeg_asset(recipe):
    return next((item for item in recipe.get('files', [])
                 if item.get('name') == FFMPEG or FFMPEG in item.get('extract', [])), None)


@lru_cache(maxsize=1)
def default_ffmpeg_hash():
    return ffmpeg_hash(read_index(DEFAULT_INDEX).get('tools', {}))


def ffmpeg_hash(recipe):
    asset = ffmpeg_asset(recipe)
    if asset:
        return asset.get('ffmpeg_sha256') if asset.get('extract') else asset.get('sha256')


@lru_cache(maxsize=8)
def binary_digest(path, stat_key):
    # Resource status is polled frequently. Recheck after replacement or modification.
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def ffmpeg_ready(root, expected):
    path = root / FFMPEG
    try:
        info = path.stat()
        key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        return info.st_size > 0 and path.is_file() and (not expected or binary_digest(path, key) == expected)
    except OSError:
        return False


def component_ready(key, root):
    _, files, snapshot = COMPONENTS[key]
    if snapshot:
        try:
            revision = (root / 'refs/main').read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            return False
        if not re.fullmatch(r'[a-f0-9]{40}', revision):
            return False
        root = root / 'snapshots' / revision
    return has_files(root, files)


def installed_component(home, key):
    return component_ready(key, home / COMPONENTS[key][0])


def reference_available(home):
    return all(installed_component(home, key) for key in ('cohere', 'cohere-runtime'))


def base_status(home, mode='nano', *, tools=None):
    if home is None:
        return dict(video=True, url=True, missing=[])
    missing = []
    if mode != 'full' and not installed_component(home, 'cohere-nano'):
        missing.append('Cohere Transcribe 2.0 Nano')
    if mode != 'nano' and not installed_component(home, 'cohere'):
        missing.append('Cohere Transcribe 2.0')
    if not installed_component(home, 'cohere-runtime'):
        missing.append('Cohere runtime')
    expected = default_ffmpeg_hash() if tools is None else ffmpeg_hash(tools)
    if not ffmpeg_ready(home / TOOLS_ROOT, expected):
        missing.append('FFmpeg')
    video = not missing
    for name in ('yt-dlp', 'Deno', 'ffprobe'):
        if not has_files(home / TOOLS_ROOT, (tool_name(name.lower()),)):
            missing.append(name)
    return dict(video=video, url=not missing, missing=missing)


def https_url(value):
    try:
        url = urlsplit(value)
        return url.scheme == 'https' and bool(url.hostname) and not (url.username or url.password)
    except (TypeError, ValueError, AttributeError):
        return False


def valid_asset(asset):
    return (isinstance(asset, dict) and https_url(asset.get('url'))
            and re.fullmatch(r'[a-f0-9]{64}', str(asset.get('sha256')))
            and type(asset.get('bytes')) is int and asset['bytes'] > 0)


def recipe_assets(recipe):
    return [asset for field in ('files', 'wheels') for asset in recipe.get(field, [])] + (
        [recipe['python']] if 'python' in recipe else [])


def recipe_size(recipe):
    return recipe['bytes'] if 'url' in recipe else sum(asset['bytes'] for asset in recipe_assets(recipe))


def cached_asset(cache, asset):
    key = sha256((asset['url'] + '\0' + asset['sha256']).encode()).hexdigest()
    return cache / key


def cached_size(cache, recipe):
    assets = [recipe] if 'url' in recipe else recipe_assets(recipe)
    try:
        if cache.resolve() != cache:
            return 0
        return sum(path.stat().st_size for asset in assets if (path := cached_asset(cache, asset)).is_file()
                   and not path.is_symlink() and path.stat().st_size <= asset['bytes'])
    except OSError:
        return 0


class ResourceDownloads:
    def __init__(self, home, index=None):
        self.home = home
        default = Path(__file__).with_name('resource-downloads.json')
        self.shared_index = default if index is None and MACOS else None
        self.index = index or DEFAULT_INDEX
        self.lock = Lock()
        self.current = None

    def cache(self, part):
        return self.home / 'Projects/.state/downloads/cache' / part

    def sources(self):
        if self.home is None:
            return {}
        entries = read_index(self.index)
        if self.shared_index is not None:
            shared = read_index(self.shared_index)
            entries = {**{key: shared[key] for key in SHARED_MODEL_DOWNLOADS if key in shared}, **entries}
        sources = {key: entry for key, entry in entries.items() if key in COMPONENTS and isinstance(entry, dict)
                and (valid_asset(entry) or (recipe_assets(entry) and all(valid_asset(asset) for asset in recipe_assets(entry))))}

        # Repair just FFmpeg if the other tools are already present.
        asset = ffmpeg_asset(sources.get('tools', {}))
        if asset and has_files(self.home / TOOLS_ROOT, TOOL_FILES[1:]):
            if asset.get('extract'):
                asset = {**asset, 'extract': [FFMPEG]}
            sources['tools'] = dict(files=[asset], repair_ffmpeg=True)
        return sources

    def ready(self, part, spec):
        return (self.home is not None and installed_component(self.home, part)
                and (part != 'tools' or ffmpeg_ready(self.home / TOOLS_ROOT, ffmpeg_hash(spec))))

    def missing_components(self, key, sources):
        return [part for part in PACKS[key][2] if not self.ready(part, sources.get(part, {}))]

    def snapshot(self):
        with self.lock:
            download = dict(self.current) if self.current else None
        if download and monotonic() - download.get('sample_at', 0) > 2:
            download['speed'] = 0
        if download:
            download.pop('sample_at', None)
        sources = self.sources()
        packs = []
        for key, (name, description, components) in PACKS.items():
            missing = self.missing_components(key, sources)
            partial = bool(missing and self.home and (
                len(missing) < len(components) or any((self.home / COMPONENTS[part][0]).exists() for part in missing)))
            downloadable = bool(missing) and all(part in sources for part in missing)
            _, shared = SHARED_COMPONENTS.get(key, (None, ()))
            removable = bool(self.home and any((self.home / COMPONENTS[part][0]).exists() for part in components
                             if part not in shared))
            packs.append(dict(id=key, name=name, description=description, available=not missing, partial=partial,
                              cuda=key in CUDA_PACKS, removable=removable,
                              downloadable=downloadable, bytes=sum(recipe_size(sources[part]) for part in missing)
                              if downloadable else None,
                              cached_bytes=sum(cached_size(self.cache(part), sources[part]) for part in missing)
                              if downloadable else 0))
        return dict(base=base_status(self.home, tools=sources.get('tools', {})), packs=packs, download=download)

    def start(self, key):
        if not isinstance(key, str) or key not in PACKS:
            raise ValueError('Choose a resource pack.')
        with self.lock:
            if self.current and self.current['status'] in BUSY_STATES:
                raise BlockingIOError('Another resource operation is in progress.')
            sources = self.sources()
            missing = self.missing_components(key, sources)
            if not missing:
                return
            if any(part not in sources for part in missing):
                raise ValueError('This build has no download source for the selected pack.')
            total = sum(recipe_size(sources[part]) for part in missing)
            self.current = dict(id=key, status='downloading', received=0, total=total, speed=0, step='Connecting…', error='')
            Thread(target=self.run, args=(missing, sources), daemon=True).start()

    def remove(self, key):
        if self.home is None or not isinstance(key, str) or key not in PACKS:
            raise ValueError('Choose an installed resource pack.')
        with self.lock:
            if self.current and self.current['status'] in BUSY_STATES:
                raise BlockingIOError('Another resource operation is in progress.')
            parts = list(PACKS[key][2])
            if key in SHARED_COMPONENTS:
                other, shared = SHARED_COMPONENTS[key]
                if (self.home / COMPONENTS[other][0]).exists():
                    parts = [part for part in parts if part not in shared]
            targets = [self.home / COMPONENTS[part][0] for part in parts]
            for target in targets:
                if target.resolve() != target or target.is_symlink() or target.is_junction():
                    raise ValueError('Resource folders must be inside the app folder and cannot be links.')
            self.current = dict(id=key, status='removing', error='')
        try:
            self.remove_parts(targets)
            self.update(status='removed')
        except (OSError, ValueError) as error:
            self.update(status='error', error=str(error))
            raise

    def remove_parts(self, targets):
        from filelock import FileLock, Timeout
        from tempfile import TemporaryDirectory

        staging = self.home / 'Projects/.state/downloads'
        if staging.resolve() != staging:
            raise ValueError('The resource staging directory cannot be a link.')
        staging.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(staging / 'install.lock', timeout=0), TemporaryDirectory(prefix='remove-', dir=staging) as trash:
                moved = []
                try:
                    for index, target in enumerate(targets):
                        if target.exists():
                            saved = Path(trash) / str(index)
                            move_resource(target, saved)
                            moved.append((saved, target))
                except OSError:
                    for saved, target in reversed(moved):
                        move_resource(saved, target)
                    raise
        except Timeout as error:
            raise BlockingIOError('Another app window is modifying the resource packs.') from error

    def update(self, **changes):
        with self.lock:
            self.current.update(changes)

    def run(self, missing, sources):
        from filelock import FileLock, Timeout

        staging = self.home / 'Projects/.state/downloads'
        try:
            if not staging.resolve().is_relative_to(self.home.resolve()):
                raise ValueError('The download directory is outside the app folder.')
            staging.mkdir(parents=True, exist_ok=True)
            with FileLock(staging / 'install.lock', timeout=0):
                for part, (path, _, _) in COMPONENTS.items():
                    clear_stage(staging / part, self.home / path)
                self.install_missing(staging, missing, sources)
        except Timeout:
            self.update(status='error', error='Another app window is installing a pack. Try again when it finishes.')
        except (OSError, ValueError, HTTPException, BadZipFile, TarError, NotImplementedError) as error:
            self.update(status='error', speed=0, error=str(error))

    def install_missing(self, staging, missing, sources):
        received = 0
        for part in missing:
            spec = sources[part]
            size = recipe_size(spec)
            if self.ready(part, spec):
                received += size
                continue
            self.update(status='downloading', received=received, speed=0)
            target = self.home / COMPONENTS[part][0]
            if not target.resolve().is_relative_to(self.home.resolve()):
                raise ValueError('The resource directory is outside the app folder.')
            target.parent.mkdir(parents=True, exist_ok=True)
            cache = self.cache(part)
            if cache.resolve() != cache:
                raise ValueError('The download cache cannot be a link.')
            if shutil.disk_usage(staging).free < size - cached_size(cache, spec):
                raise ValueError('There is not enough free space to download this pack.')
            scratch = staging / part
            scratch.mkdir()
            try:
                unpacked = scratch / 'files'
                unpacked.mkdir()
                if 'url' in spec:
                    archive = scratch / 'pack.zip'
                    self.fetch(archive, spec, received, cache=cache)
                    self.update(status='installing', received=received + size, speed=0, step='Unpacking files…')
                    unpack(archive, unpacked)
                else:
                    self.install_recipe(spec, scratch, unpacked, received, cache)
                    if MACOS and part == 'higgs':
                        if __package__:
                            from .higgs_gguf import upgrade_studio_checkpoint
                        else:
                            from higgs_gguf import upgrade_studio_checkpoint

                        self.update(status='installing', speed=0, step='Preparing Higgs weights for Metal…')
                        upgrade_studio_checkpoint(unpacked / 'q4_k_m.gguf')
                received += size
                self.update(status='installing', received=received, speed=0, step='Checking installed files…')
                if part == 'tools' and not ffmpeg_ready(unpacked, ffmpeg_hash(spec)):
                    raise ValueError('FFmpeg failed its checksum. Retry the download.')
                if part == 'tools' and spec.get('repair_ffmpeg'):
                    (unpacked / FFMPEG).replace(target / FFMPEG)
                elif not component_ready(part, unpacked):
                    raise ValueError('The downloaded pack is missing required files.')
                else:
                    install_component(unpacked, target, scratch / 'old')
                if cache.is_dir():
                    for asset in cache.iterdir():
                        asset.unlink()
                    cache.rmdir()
            finally:
                clear_stage(scratch, target)
        self.update(status='complete', received=received, speed=0)

    def install_recipe(self, recipe, scratch, unpacked, received, cache):
        for item in recipe.get('files', []):
            name = resource_path(item['name'])
            destination = scratch / name.name if item.get('extract') else unpacked / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.fetch(destination, item, received, cache=cache)
            received += item['bytes']
            if item.get('extract'):
                self.update(status='installing', speed=0, step='Unpacking files…')
                if item.get('format') == 'speaker-wheel':
                    (unpacked / 'lib').mkdir(exist_ok=True)
                    unpack(destination, unpacked / 'lib')
                elif item.get('format') == 'tar':
                    unpack_tools_tar(destination, unpacked, item['extract'])
                else:
                    unpack(destination, unpacked, select=item['extract'])
                destination.unlink()
            if MACOS and item.get('executable'):
                for name in item.get('extract') or [item['name']]:
                    (unpacked / resource_path(name)).chmod(0o755)
        if 'revision' in recipe:
            revision = recipe['revision']
            if not re.fullmatch(r'[a-f0-9]{40}', revision):
                raise ValueError('The model revision is invalid.')
            (unpacked / 'refs').mkdir(exist_ok=True)
            (unpacked / 'refs/main').write_text(revision, encoding='ascii')
        if 'wheels' not in recipe and 'pip' not in recipe:
            return
        if 'python' in recipe:
            item = recipe['python']
            package = scratch / 'python.zip'
            self.fetch(package, item, received, cache=cache)
            received += item['bytes']
            self.update(status='installing', speed=0, step='Preparing Python…')
            unpack(package, unpacked, prefix='tools/')
            package.unlink()
        else:
            self.update(status='installing', speed=0, step='Preparing Python…')
            python_root = Path(sys.base_prefix) if MACOS else Path(sys.executable).parent
            shutil.copytree(python_root, unpacked, dirs_exist_ok=True, symlinks=MACOS,
                            ignore=shutil.ignore_patterns('site-packages', '__pycache__'))
        wheels = scratch / 'packages'
        wheels.mkdir()
        for item in recipe['wheels']:
            name = resource_path(item['name'])
            if len(name.parts) != 1:
                raise ValueError('Invalid Python package name.')
            self.fetch(wheels / name, item, received, cache=cache, step='Downloading Python packages…')
            received += item['bytes']
        self.update(status='installing', speed=0, step='Installing Python packages…')
        install_python(unpacked, wheels, scratch)
        if 'pip' in recipe:
            self.update(step='Installing model dependencies…')
            run_python(unpacked, [*pip_install_options(unpacked / 'Lib'),
                                  '--index-url', 'https://pypi.org/simple', *recipe['pip']], scratch)
        self.update(step='Checking Python runtime…')
        run_python(unpacked, ['-c', recipe['check']], scratch)

    def fetch(self, archive, spec, previous, *, cache, step=None):
        cache.mkdir(parents=True, exist_ok=True)
        partial = cached_asset(cache, spec)
        if partial.is_symlink() or partial.is_junction():
            raise ValueError('Cached downloads cannot be links.')
        expected = spec['bytes']
        size = partial.stat().st_size if partial.is_file() else 0
        if size >= expected:
            with partial.open('rb') as stream:
                valid = size == expected and file_digest(stream, 'sha256').hexdigest() == spec['sha256']
            if not valid:
                partial.unlink()
                size = 0
        step = step or 'Downloading ' + archive.name + '…'
        if size < expected:
            self.update(status='downloading', speed=0, received=previous + size,
                        step='Resuming ' + archive.name + '…' if size else step)
            self.download_asset(partial, spec, previous, size, step)
        self.update(received=previous + expected)
        try:
            os.link(partial, archive)
        except OSError:
            shutil.copyfile(partial, archive)

    def download_asset(self, partial, spec, previous, size, step):
        expected = spec['bytes']
        url = spec['url']
        request = Request(url, headers={'Range': f'bytes={size}-'}) if size else url
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as error:
            if not size or error.code != 416:
                raise
            error.close()
            response = urlopen(url, timeout=30)
        with response:
            if not https_url(response.geturl()):
                raise ValueError('The download must use HTTPS.')
            status = getattr(response, 'status', 200)
            if status == 206 and response.headers.get('Content-Range') != f'bytes {size}-{expected - 1}/{expected}':
                partial.unlink(missing_ok=True)
                raise ValueError('The download server returned a different range. Retry the download.')
            if status != 206:
                size = 0
                self.update(received=previous, step=step)
            last_at, last_size = monotonic(), size
            oversize = False
            read = getattr(response, 'read1', response.read)
            with partial.open('ab' if size else 'wb') as output:
                while block := read(1024 * 1024):
                    if size + len(block) > expected:
                        oversize = True
                        break
                    output.write(block)
                    size += len(block)
                    now = monotonic()
                    if now - last_at >= .4 or size == expected:
                        speed = round((size - last_size) / max(.001, now - last_at))
                        self.update(received=previous + size, speed=speed, sample_at=now)
                        last_at, last_size = now, size
            if oversize:
                partial.unlink()
                raise ValueError('The downloaded pack has an unexpected size.')
        if size != expected:
            raise ValueError('The download was interrupted. Resume to continue.')
        with partial.open('rb') as stream:
            valid = file_digest(stream, 'sha256').hexdigest() == spec['sha256']
        if not valid:
            partial.unlink()
            raise ValueError('The download failed its checksum. Retry the download.')


def read_index(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def run_python(runtime, arguments, scratch):
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('PYTHON', 'PIP_'))}
    temporary = scratch / 'tmp'
    temporary.mkdir(exist_ok=True)
    environment.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary),
                       PYTHONUTF8='1', PYTHONNOUSERSITE='1', PIP_CONFIG_FILE=os.devnull)
    log = scratch / 'setup.log'
    with log.open('wb') as output:
        result = subprocess.run([str(runtime / PYTHON_EXECUTABLE), '-B', *map(str, arguments)], cwd=runtime, env=environment,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        with log.open('rb') as output:
            output.seek(max(0, log.stat().st_size - 1500))
            detail = output.read().decode('utf-8', 'replace').strip()
        raise ValueError('Python setup failed. ' + detail)


def pip_install_options(library):
    pip = next((library / 'ensurepip/_bundled').glob('pip-*.whl'), None)
    if pip is None:
        raise ValueError('The packaged Python installer could not be found.')
    command = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("pip",run_name="__main__")')
    return ['-c', command, pip, '--isolated', '--disable-pip-version-check', 'install', '--no-cache-dir', '--no-compile']


def install_python(runtime, wheels, scratch):
    library = Path(sys.base_prefix) / ('lib/python3.12' if MACOS else 'Lib')
    options = [*pip_install_options(library), '--no-index', '--no-deps', '--no-build-isolation']
    packages = sorted(wheels.iterdir())
    for is_wheel in (True, False):
        files = [path.as_uri() for path in packages if (path.suffix == '.whl') == is_wheel]
        if files:
            requirements = scratch / 'requirements.txt'
            requirements.write_text('\n'.join(files) + '\n', encoding='utf-8')
            run_python(runtime, [*options, '-r', requirements], scratch)


def resource_path(name):
    segments = name.split('/')
    if any(part in ('', '.', '..') or part.endswith(('.', ' ')) or
           re.search(r'[\\:<>"|?*\x00-\x1f]', part) or PureWindowsPath(part).is_reserved() for part in segments):
        raise ValueError('The resource archive contains an invalid path.')
    return Path(*segments)


def unpack(archive, destination, select=None, prefix=''):
    with ZipFile(archive) as package:
        entries = [(item, item.filename.removeprefix(prefix).rstrip('/')) for item in package.infolist()
                   if item.filename.startswith(prefix) and item.filename.rstrip('/') != prefix.rstrip('/')]
        if select:
            entries = [(item, name.rsplit('/', 1)[-1]) for item, name in entries if name.rsplit('/', 1)[-1] in select]
        if sum(item.file_size for item, _ in entries) > shutil.disk_usage(destination).free:
            raise ValueError('There is not enough free space to unpack this resource pack.')
        seen = set()
        for item, name in entries:
            if name.casefold() in seen:
                raise ValueError('The resource archive contains an invalid path.')
            seen.add(name.casefold())
            target = destination / resource_path(name)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(item) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)


def unpack_tools_tar(archive, destination, select):
    with open_tar(archive, 'r:*') as package:
        for member in package:
            name = member.name.rsplit('/', 1)[-1]
            if member.isfile() and name in select:
                with package.extractfile(member) as source, (destination / resource_path(name)).open('xb') as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)


def install_component(source, target, old):
    if target.exists():
        move_resource(target, old)
    try:
        move_resource(source, target)
    except OSError:
        if old.exists():
            move_resource(old, target)
        raise


def move_resource(source, target):
    deadline = monotonic() + 30
    delay = 0.25
    while True:
        try:
            source.rename(target)
            return
        except OSError as error:
            if getattr(error, 'winerror', None) not in (5, 32, 33) or monotonic() >= deadline:
                raise
            sleep(delay)
            delay = min(delay * 2, 1)


def clear_stage(stage, target):
    if not stage.exists():
        return
    if stage.resolve() != stage:
        raise ValueError('The download directory cannot be a link.')
    backup = stage / 'old'
    if backup.exists() and not target.exists():
        if target.resolve() != target or backup.resolve() != backup:
            raise ValueError('The resource directory cannot be a link.')
        target.parent.mkdir(parents=True, exist_ok=True)
        move_resource(backup, target)
    shutil.rmtree(stage)
