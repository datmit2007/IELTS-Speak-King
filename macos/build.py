"""Build an Apple silicon app bundle and disk image from the common source."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build_windows import include

TITLE = 'IELTS Speak King'
PYTHON_RELEASE = (
    'https://github.com/astral-sh/python-build-standalone/releases/download/20261211/'
    'cpython-3.12.16%2B20261211-aarch64-apple-darwin-install_only.tar.gz'
)
PYTHON_SHA256 = 'd23c2f686408b109ed02e3ad3aa23cbd7dcc2da2cc98b52a7992f1b368a74d97'
FILELOCK_REQUIREMENT = 'filelock==3.32.3 --hash=sha256:7f0ca4bcc0e181c60dbbd8aa9ab5b120ebb99e4e064e83636340056f833a1f09'


def run(*arguments, **options):
    subprocess.run([os.fspath(arg) for arg in arguments], check=True, **options)


def make_icon(resources, work):
    # Use the approved 1024 px export of macos/SpeakKing.svg for consistent rendering.
    source = ROOT / 'macos' / 'SpeakKing.png'
    iconset = work / 'SpeakKing.iconset'
    iconset.mkdir()
    for points in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = '@2x' if scale == 2 else ''
            target = iconset / f'icon_{points}x{points}{suffix}.png'
            pixels = points * scale
            if pixels == 1024:
                shutil.copyfile(source, target)
            else:
                run('sips', '-z', str(pixels), str(pixels), source, '--out', target)
    run('iconutil', '-c', 'icns', iconset, '-o', resources / 'SpeakKing.icns')


def build(output, version, archive=None, wheel_directory=None, smoke_ui=False):
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise ValueError('Build this package on an Apple silicon Mac.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='speak-king-', dir=output.parent) as directory:
        work = Path(directory)
        stage = work / 'image'
        bundle = stage / (TITLE + '.app')
        resources = bundle / 'Contents/Resources'
        executable = bundle / 'Contents/MacOS/SpeakKing'
        executable.parent.mkdir(parents=True)
        resources.mkdir()
        with (bundle / 'Contents/Info.plist').open('wb') as target:
            plistlib.dump({
                'CFBundleName': TITLE, 'CFBundleDisplayName': TITLE,
                'CFBundleIdentifier': 'io.github.datmit2007.ielts-speak-king',
                'CFBundlePackageType': 'APPL', 'CFBundleExecutable': executable.name,
                'CFBundleIconFile': 'SpeakKing.icns', 'CFBundleShortVersionString': version,
                'CFBundleVersion': version, 'LSMinimumSystemVersion': '15.0',
                'NSHighResolutionCapable': True,
            }, target)
        make_icon(resources, work)
        for name in ('index.html', 'AGENTS.md'):
            shutil.copy2(ROOT / name, resources / name)
        app = resources / 'app'
        app.mkdir()
        for path in sorted((ROOT / 'app').iterdir()):
            if path.is_file() and path.name not in ('catalog.js', 'SpeakKing.ico') and include(path, ROOT / 'app'):
                shutil.copy2(path, app / path.name)
        (app / 'catalog.js').write_text('window.listeningCatalog = [];\n', encoding='utf-8')

        if archive is None:
            archive = work / 'python.tar.gz'
            run('curl', '-fLsS', '--retry', '3', '-o', archive, PYTHON_RELEASE)
        with archive.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != PYTHON_SHA256:
                raise ValueError('The Python runtime checksum does not match.')
        core = resources / 'runtime/core'
        core.mkdir(parents=True)
        run('tar', '-xzf', archive, '--strip-components=1', '-C', core)
        python = core / 'bin/python3'
        requirements = work / 'core-requirements.txt'
        requirements.write_text(FILELOCK_REQUIREMENT + '\n', encoding='ascii')
        pip = [python, '-B', '-m', 'pip', '--isolated', '--disable-pip-version-check', 'install',
               '--no-deps', '--no-compile', '--require-hashes', '-r', requirements]
        if wheel_directory:
            pip += ['--no-index', '--find-links', wheel_directory]
        run(*pip)
        run('swiftc', '-O', '-swift-version', '5', '-target', 'arm64-apple-macosx15.0',
            '-module-cache-path', work / 'swift', ROOT / 'macos/Launcher.swift', '-o', executable)
        run('codesign', '--force', '--deep', '--sign', '-', bundle)
        run('codesign', '--verify', '--deep', '--strict', bundle)
        run(executable, '--smoke-ui' if smoke_ui else '--smoke-test',
            env={**os.environ, 'SPEAK_KING_HOME': str(work / 'test-data')}, timeout=35)
        (stage / 'Applications').symlink_to('/Applications')
        run('hdiutil', 'create', '-quiet', '-volname', TITLE, '-format', 'UDZO',
            '-srcfolder', stage, work / 'build.dmg')
        (work / 'build.dmg').replace(output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--version', default='1.2.0')
    parser.add_argument('--runtime-archive', type=Path)
    parser.add_argument('--wheel-directory', type=Path)
    parser.add_argument('--smoke-ui', action='store_true')
    options = parser.parse_args()
    print(build(options.output.resolve(), options.version, options.runtime_archive,
                options.wheel_directory, options.smoke_ui))
