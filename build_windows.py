import argparse
from importlib.util import find_spec
from pathlib import Path
import shutil
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def include(path, root):
    parts = path.relative_to(root).parts
    return (not any(part in ('__pycache__', '.git', '.pytest_cache') for part in parts)
            and path.suffix.lower() not in ('.pyc', '.pyo', '.pdb')
            and not path.name.startswith('~'))


def stage_splash(target):
    icon = (ROOT / 'app' / 'SpeakKing.ico').read_bytes()
    count = struct.unpack_from('<H', icon, 4)[0]
    images = []
    for i in range(count):
        width, height, _, _, _, _, size, offset = struct.unpack_from('<4B2H2I', icon, 6 + i * 16)
        frame = icon[offset:offset + size]
        if frame.startswith(b'\x89PNG\r\n\x1a\n'):
            images.append(((width or 256) * (height or 256), frame))
    if not images:
        raise ValueError('The app icon must have a PNG frame for the startup window.')
    target.write_bytes(max(images, key=lambda image: image[0])[1])


def stage_core(staged):
    home = Path(sys.base_prefix).resolve()
    module = find_spec('filelock')
    if sys.version_info[:2] != (3, 12) or not (home / 'python312.dll').is_file():
        raise ValueError('Use an x64 Windows Python 3.12 installation to package the core runtime.')
    if not module or not module.origin:
        raise ValueError('Install filelock in the build Python environment.')
    core = staged / 'core'
    core.mkdir(parents=True)
    for file in sorted(home.iterdir()):
        if file.is_file() and (file.suffix.lower() in ('.exe', '.dll') or file.name in ('LICENSE.txt', 'NEWS.txt')):
            shutil.copy2(file, core / file.name)
    for name in ('Lib', 'DLLs', 'tcl'):
        folder = home / name
        if folder.is_dir():
            shutil.copytree(folder, core / name, ignore=shutil.ignore_patterns('site-packages', '__pycache__'))
    shutil.copytree(Path(module.origin).parent, core / 'Lib/site-packages/filelock',
                    ignore=shutil.ignore_patterns('__pycache__'))


def publish(staged_files, work, launcher, executable):
    for _, target in staged_files:
        if target.resolve() != target or target.is_symlink() or target.is_junction():
            raise ValueError(f'The installation path cannot be a link: {target}')
    moved = []
    try:
        for staged, target in staged_files:
            previous = work / f'previous-{len(moved)}'
            if target.exists():
                target.rename(previous)
            moved.append((staged, target, previous))
            staged.rename(target)
        launcher.replace(executable)
    except OSError:
        for staged, target, previous in reversed(moved):
            if target.exists() and not staged.exists():
                target.rename(staged)
            if previous.exists():
                previous.rename(target)
        raise


def build(launcher, refresh_core=False):
    app_files = ROOT / 'App Files'
    exe = ROOT / 'IELTS Speak King.exe'
    if app_files.resolve() != app_files or app_files.is_junction():
        raise ValueError('App Files must be a folder next to the launcher.')
    if exe.is_symlink():
        raise ValueError('IELTS Speak King.exe must be a file in the project folder.')
    app_files.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.p-', dir=ROOT) as temporary:
        work = Path(temporary).resolve()
        if work.parent != ROOT:
            raise ValueError('The staging folder must be inside the project folder.')
        loader = work / 'WebView2Loader.dll'
        shutil.copyfile(ROOT / 'desktop' / '.build' / loader.name, loader)
        splash = work / 'Splash.png'
        stage_splash(splash)
        staged_exe = work / 'launcher.exe'
        shutil.copyfile(launcher, staged_exe)
        updates = [(loader, app_files / loader.name), (splash, app_files / splash.name)]
        runtime = app_files / 'runtime'
        if refresh_core or not (runtime / 'core/python.exe').is_file():
            if Path(sys.executable).resolve().is_relative_to(runtime.resolve()):
                raise ValueError('Set SPEAK_KING_BUILD_PYTHON to an external x64 Windows Python 3.12 with filelock to refresh the core.')
            core = work / 'runtime'
            stage_core(core)
            updates.append((core, runtime))
        publish(updates, work, staged_exe, exe)
    print(f'{exe} ({exe.stat().st_size / 1e6:.2f} MB)', flush=True)
    print(f'Ready-to-run files: {app_files}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Build the IELTS Speak King desktop distribution.')
    parser.add_argument('--launcher', type=Path, required=True)
    parser.add_argument('--refresh-runtimes', action='store_true', help='Refresh the core runtime from the build Python')
    options = parser.parse_args()
    build(options.launcher.resolve(strict=True), options.refresh_runtimes)
