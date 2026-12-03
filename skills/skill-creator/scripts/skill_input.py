"""Capture local skills as bounded, inert snapshots before inspection or editing."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import struct
import tempfile
import zipfile

from scripts.file_policy import (
    MAX_FILE_BYTES, MAX_TREE_BYTES, SourceFile, copy_snapshot, defensive_path,
    excluded, snapshot,
)

MAX_SOURCE_FILES = 10_000
MAX_ARCHIVE_BYTES = 110 * 1024 * 1024
MAX_DIRECTORY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class CapturedSkill:
    """A private copy and the exact retained bytes from the selected input."""

    root: Path
    files: dict[str, SourceFile]
    digest: str
    excluded: list[str]


def source_digest(files: dict[str, SourceFile]) -> str:
    """Bind literal names, modes, and every captured byte, including review.yaml."""
    entries = {name: {'sha256': hashlib.sha256(item.data).hexdigest(), 'mode': item.mode}
               for name, item in sorted(files.items())}
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def _check_name(name: str) -> str:
    """Reject unsafe archive spellings without rewriting the name used on disk."""
    view = defensive_path(name)
    for spelling in (name, view):
        if ('\\' in spelling or '\x00' in spelling or PureWindowsPath(spelling).anchor
                or PurePosixPath(spelling).is_absolute()
                or any(part in {'', '.', '..'} or ':' in part or part.endswith((' ', '.'))
                       or PureWindowsPath(part).is_reserved()
                       for part in spelling.rstrip('/').split('/'))):
            raise ValueError('Unsafe skill archive entry')
    return view.rstrip('/').casefold()


def _directory_preflight(root: Path) -> list[str]:
    """Bound file counts before the shared link-free byte snapshot is collected."""
    count = 0
    skipped: list[str] = []

    def visit(directory: Path, relative: Path) -> None:
        nonlocal count
        with os.scandir(directory) as entries:
            for entry in entries:
                rel = relative / entry.name
                count += 1
                if count > MAX_SOURCE_FILES:
                    raise ValueError('Skill input contains too many entries')
                if excluded(rel, review=True):
                    skipped.append(rel.as_posix())
                    continue
                if entry.is_symlink() or (directory / entry.name).is_junction():
                    raise ValueError('Links are not allowed in skill inputs')
                if entry.is_dir(follow_symlinks=False):
                    visit(directory / entry.name, rel)

    visit(root, Path())
    return sorted(skipped)


def _archive_files(path: Path) -> tuple[dict[str, SourceFile], list[str]]:
    """Read a flat or singly rooted .skill ZIP without invoking extractall."""
    initial = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(initial.st_mode):
        raise ValueError('Skill archive must be a regular file')
    if initial.st_size > MAX_ARCHIVE_BYTES:
        raise ValueError('Skill archive exceeds compressed size limit')
    files: dict[str, SourceFile] = {}
    skipped: list[str] = []
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (initial.st_dev, initial.st_ino):
            raise ValueError('Skill archive changed during capture')
        return _read_archive(stream, files, skipped)


def _read_archive(stream, files: dict[str, SourceFile], skipped: list[str]) -> tuple[dict[str, SourceFile], list[str]]:
    """Read only the opened regular archive handle, avoiding a second path lookup."""
    _check_archive_directory(stream)
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_SOURCE_FILES:
            raise ValueError('Skill archive contains too many entries')
        keys: set[str] = set()
        for item in entries:
            key = _check_name(item.filename)
            if key in keys:
                raise ValueError('Skill archive contains duplicate or ambiguous entries')
            keys.add(key)
            mode = item.external_attr >> 16
            if item.flag_bits & 1 or stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError('Skill archive contains encrypted or special entries')
            if stat.S_IFMT(mode) == stat.S_IFDIR and not item.is_dir():
                raise ValueError('Skill archive has inconsistent entry types')
        names = [item.filename for item in entries if not item.is_dir()]
        if 'SKILL.md' in names:
            prefix = ''
        else:
            roots = {PurePosixPath(name).parts[0] for name in names}
            if len(roots) != 1:
                raise ValueError('Skill archive must contain exactly one skill root')
            prefix = next(iter(roots), '') + '/'
            if prefix + 'SKILL.md' not in names:
                raise ValueError('Skill input requires SKILL.md')
        total = 0
        for item in entries:
            if item.is_dir():
                continue
            if not item.filename.startswith(prefix):
                raise ValueError('Skill archive must contain exactly one skill root')
            name = item.filename[len(prefix):]
            total += item.file_size
            if item.file_size > MAX_FILE_BYTES or total > MAX_TREE_BYTES:
                raise ValueError('Skill archive exceeds expanded size limits')
            if excluded(Path(name), review=True):
                skipped.append(name)
                continue
            with archive.open(item) as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) != item.file_size or len(data) > MAX_FILE_BYTES:
                raise ValueError('Skill archive entry size is invalid')
            mode = stat.S_IMODE(item.external_attr >> 16) & 0o777
            files[name] = SourceFile(data, mode or 0o644)
    return files, sorted(skipped)


def _check_archive_directory(stream) -> None:
    """Bound ZIP metadata and actual entry count before ZipFile allocates objects."""
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(max(0, size - 65557))
    tail = stream.read(65557)
    end = tail.rfind(b'PK\x05\x06')
    if end < 0 or len(tail) - end < 22:
        raise ValueError('Skill input is not a regular ZIP archive')
    _, disk, directory_disk, disk_count, count, length, offset, comment = struct.unpack('<4s4H2LH', tail[end:end + 22])
    if (disk or directory_disk or disk_count != count or count > MAX_SOURCE_FILES
            or length > MAX_DIRECTORY_BYTES or offset + length > size
            or end + 22 + comment != len(tail)):
        raise ValueError('Skill archive metadata exceeds supported bounds')
    stream.seek(offset)
    directory = stream.read(length)
    position = 0
    actual = 0
    while position < len(directory):
        if directory[position:position + 4] != b'PK\x01\x02' or len(directory) - position < 46:
            raise ValueError('Skill archive central directory is malformed')
        name, extra, note = struct.unpack('<3H', directory[position + 28:position + 34])
        position += 46 + name + extra + note
        actual += 1
        if actual > MAX_SOURCE_FILES:
            raise ValueError('Skill archive contains too many entries')
    if position != len(directory) or actual != count:
        raise ValueError('Skill archive entry count is inconsistent')
    stream.seek(0)


def study_source_digest(files: dict[str, SourceFile]) -> str:
    """Bind portable input bytes and executable intent, not host write bits.

    Per-run candidate replay still uses full mode-sensitive source_digest.
    """
    return source_digest({name: SourceFile(item.data, 0o755 if item.mode & 0o111 else 0o644)
                          for name, item in files.items()})


@contextmanager
def capture_skill(path: Path | str) -> Iterator[CapturedSkill]:
    """Yield a private immutable-input copy; never run supplied skill code."""
    supplied = Path(path)
    initial = supplied.stat(follow_symlinks=False)
    if supplied.is_symlink() or supplied.is_junction():
        raise ValueError('Links are not allowed as skill inputs')
    source = supplied.resolve(strict=True)
    resolved = source.stat(follow_symlinks=False)
    if (resolved.st_dev, resolved.st_ino) != (initial.st_dev, initial.st_ino):
        raise ValueError('Skill input changed during capture')
    try:
        if source.is_dir():
            skipped = _directory_preflight(source)
            files = snapshot(source, review=True)
            current = source.stat(follow_symlinks=False)
            if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (resolved.st_dev, resolved.st_ino):
                raise ValueError('Skill input changed during capture')
        elif source.is_file() and source.suffix.lower() == '.skill':
            files, skipped = _archive_files(source)
        else:
            raise ValueError('Expected a skill directory or .skill archive')
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError('Could not capture a bounded, regular skill input') from exc
    if len(files) > MAX_SOURCE_FILES or 'SKILL.md' not in files:
        raise ValueError('Skill input requires SKILL.md within the file-count limit')
    with tempfile.TemporaryDirectory(prefix='bsc-input-') as directory:
        root = Path(directory) / 'skill'
        copy_snapshot(files, root)
        yield CapturedSkill(root, files, source_digest(files), skipped)
