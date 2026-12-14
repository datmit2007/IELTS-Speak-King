"""Archive the ready-to-run launcher and its minimal application files."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from app.resources import PACKS, ResourceDownloads
from build_windows import ROOT, include


def build_share(home, output, include_chatgpt_voice=False):
    files = home / 'App Files'
    app = home / 'app'
    downloads = ResourceDownloads(home, app / 'resource-downloads.json').sources()
    if any(part not in downloads for _, _, parts in PACKS.values() for part in parts):
        raise ValueError('Build the desktop app with the online resource sources before creating the share archive.')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix('.tmp')
    try:
        with ZipFile(temporary, 'w', ZIP_DEFLATED, compresslevel=5) as archive:
            for name in ('IELTS Speak King.exe', 'AGENTS.md', 'index.html'):
                archive.write(home / name, 'IELTS Speak King/' + name)
            for file in sorted(app.iterdir()):
                if (file.is_file() and file.name not in ('catalog.js', 'higgs_gguf.py', 'higgs_metal.py',
                                                        'resource-downloads-macos.json')
                        and include(file, app)):
                    archive.write(file, 'IELTS Speak King/app/' + file.name)
            archive.writestr('IELTS Speak King/app/catalog.js', 'window.listeningCatalog = [];\n')
            if include_chatgpt_voice:
                for name in ('voice.json', 'reference.wav'):
                    voice = 'Projects/voices/chatgpt/' + name
                    archive.write(home / voice, 'IELTS Speak King/' + voice)
            for file in sorted(files.rglob('*')):
                if file.is_file() and include(file, files):
                    archive.write(file, 'IELTS Speak King/App Files/' + file.relative_to(files).as_posix())
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'Share/IELTS Speak King.zip')
    parser.add_argument('--include-chatgpt-voice', action='store_true',
                        help='Bundle the ChatGPT reference voice from Projects/voices/chatgpt')
    args = parser.parse_args()
    try:
        archive = build_share(ROOT, args.output.resolve(), include_chatgpt_voice=args.include_chatgpt_voice)
        print(f'{archive} ({archive.stat().st_size / 1e6:.1f} MB)')
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
