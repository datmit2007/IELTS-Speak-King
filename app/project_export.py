"""Build a portable video project without copying the media to a temporary ZIP."""

from contextlib import contextmanager
import json
import shutil
from zipfile import ZIP_STORED, ZipFile

from workflow import folder_label, player_document, validate


def srt_time(ms):
    seconds, millis = divmod(round(ms), 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02},{millis:03}'


def subtitles(cues):
    for index, cue in enumerate(cues, 1):
        yield str(index)
        yield f"{srt_time(cue['start_ms'])} --> {srt_time(cue['end_ms'])}"
        for field in ('en', 'vi'):
            line = ' '.join(cue[field].split())
            if line:
                yield line
        yield ''


def project_file(project, name):
    candidate = project / name
    if candidate.resolve(strict=True) != candidate or not candidate.is_file():
        raise ValueError('The project files must stay inside the video folder.')
    return candidate


@contextmanager
def open_export(projects, folder):
    if (not folder or folder in ('.', '..') or folder.startswith('.')
            or any(char in folder for char in '/\\:\x00')):
        raise ValueError('Choose a saved video.')
    project = projects / folder
    if project.resolve(strict=True) != project or not project.is_dir():
        raise ValueError('Choose a video inside the library.')
    data = json.loads(project_file(project, 'transcript.json').read_text(encoding='utf-8-sig'))
    validate(data)
    media = project_file(project, data['media'])
    chapters = data.get('chapters') or []
    page = player_document(data, chapters=chapters, offline=True)
    public_transcript = {key: value for key, value in data.items() if key not in ('input', 'source_video')}
    with media.open('rb') as source:
        yield folder_label(data['title']).strip('. ') or 'Video', data['media'], source, {
            'index.html': page,
            'subtitles.srt': '\n'.join(subtitles(data['cues'])) + '\n',
            'transcript.json': json.dumps(public_transcript, ensure_ascii=False, indent=2),
        }


def write_zip(destination, name, media_name, media, files):
    with ZipFile(destination, 'w', compression=ZIP_STORED) as archive:
        root = name + '/'
        for filename, content in files.items():
            archive.writestr(root + filename, content.encode('utf-8'))
        with archive.open(root + media_name, 'w', force_zip64=True) as video:
            shutil.copyfileobj(media, video, length=1024 * 1024)
