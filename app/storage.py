"""Inventory and cleanup of app-owned logs and leftover work files."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import shutil
import time


JOB_ID = r'[0-9a-f]{32}'
LOG_LIMIT = 1024 * 1024
TEMP_AGE = 24 * 60 * 60
TRUNCATED = b'\n[Older log output omitted to limit file size.]\n'


class JobLog:
    """Keep the start and recent output while bounding a live job log."""

    def __init__(self, stream, limit=LOG_LIMIT):
        self.stream = stream
        self.limit = limit

    def write(self, line):
        data = line.encode('utf-8', errors='replace')
        if self.stream.tell() + len(data) > self.limit:
            keep = self.limit // 4
            size = self.stream.tell()
            self.stream.seek(0)
            head = self.stream.read(keep)
            self.stream.seek(max(keep, size - keep))
            tail = self.stream.read(keep)
            self.stream.seek(0)
            self.stream.truncate()
            self.stream.write(head.decode('utf-8', errors='ignore').encode('utf-8'))
            self.stream.write(TRUNCATED)
            self.stream.write(tail.decode('utf-8', errors='ignore').encode('utf-8'))
            data = data[-(self.limit - self.stream.tell()):].decode('utf-8', errors='ignore').encode('utf-8')
        self.stream.write(data)
        self.stream.flush()


@dataclass(frozen=True)
class Item:
    path: Path
    size: int
    modified: int
    directory: bool


def inspect(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError('Linked files are outside cleanup scope.')
    info = path.stat()
    directory = path.is_dir()
    size, modified = (0 if directory else info.st_size), info.st_mtime_ns
    if directory:
        for child in path.iterdir():
            item = inspect(child)
            size += item.size
            modified = max(modified, item.modified)
    return Item(path, size, modified, directory)


@dataclass(frozen=True)
class Group:
    kind: str
    label: str
    items: tuple

    def preview(self):
        signature = [(str(item.path), item.size, item.modified, item.directory) for item in self.items]
        return dict(id=sha256(repr(signature).encode('utf-8')).hexdigest(), kind=self.kind, label=self.label,
                    bytes=sum(item.size for item in self.items), count=len(self.items))


def inventory(state, asr, *, current_id, saved_folders):
    logs, temporary, unfinished = [], [], []
    stale_before = (time.time() - TEMP_AGE) * 1e9
    for root in (state, asr):
        if not root.is_dir() or root.resolve() != root:
            continue
        for path in sorted(root.iterdir()):
            name = path.name
            current = current_id and (name == current_id or name.startswith(current_id + '.'))
            if root == state:
                if re.fullmatch(JOB_ID + r'\.log', name):
                    target, directory = logs, False
                elif re.fullmatch(JOB_ID + r'(?:\.(?:txt|stop))?', name) and not current:
                    target, directory = temporary, '.' not in name
                else:
                    continue
            elif name in saved_folders:
                continue
            elif name.startswith(('.preparing-', '.downloading-')):
                target, directory = unfinished, True
            elif name.endswith('.incomplete') and (path / 'transcript.json').is_file():
                target, directory = unfinished, True
            else:
                continue
            try:
                if path.is_dir() != directory:
                    continue
                item = inspect(path)
            except (OSError, ValueError):
                continue
            work_in_progress = name.startswith(('.preparing-', '.downloading-'))
            if (target is not temporary and not work_in_progress) or item.modified < stale_before:
                target.append(item)
    groups = []
    if logs:
        groups.append(Group('logs', 'Task logs', tuple(logs)))
    if temporary:
        groups.append(Group('temporary', 'Temporary files', tuple(temporary)))
    for item in unfinished:
        name = item.path.name
        if name.startswith('.preparing-'):
            label = 'Interrupted video preparation · ' + name.removeprefix('.preparing-')
        elif name.startswith('.downloading-'):
            label = 'Interrupted video download · ' + name.removeprefix('.downloading-')
        else:
            label = name.removesuffix('.incomplete')
        groups.append(Group('unfinished', label, (item,)))
    return groups


def remove(groups):
    removed, failed = 0, 0
    for group in groups:
        for item in group.items:
            try:
                if item.path.parent.resolve() != item.path.parent or inspect(item.path) != item:
                    failed += 1
                    continue
                if item.directory:
                    shutil.rmtree(item.path)
                else:
                    item.path.unlink()
                removed += item.size
            except (OSError, ValueError):
                failed += 1
    return dict(bytes=removed, failed=failed)
