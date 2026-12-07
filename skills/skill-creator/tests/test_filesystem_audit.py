"""Local filesystem attack regressions; no subprocesses or model calls."""
from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.compiler_context import CompilerContext
from scripts.file_policy import (
    SourceFile, copy_snapshot, excluded_paths, package_files, snapshot, validate_source_name,
)
from scripts.skill_ir import Skill
from scripts.stages.package_stage import PackageStage


UNSAFE_NAMES = [
    '../outside.txt', '/absolute.txt', 'nested/../../outside.txt',
    r'..\outside.txt', r'nested\..\outside.txt', r'C:\outside.txt',
    'notes.txt:payload', 'nested//file.txt', 'nested/./file.txt',
    'NUL', 'con.txt', 'nested/LPT1.txt', 'COM¹.log', 'file.', 'file ',
    'NUL .txt', 'nested/cOn  .md', 'LPT² .log', 'COM³.txt',
    'line\nbreak.txt', 'nul\x00.txt',
]


@pytest.mark.parametrize('name', UNSAFE_NAMES)
def test_copy_snapshot_rejects_unsafe_keys_before_writing(tmp_path, name):
    target = tmp_path / 'copy'
    files = {'SKILL.md': SourceFile(b'valid', 0o644), name: SourceFile(b'attack', 0o644)}
    with pytest.raises(ValueError, match='Unsafe portable source path'):
        copy_snapshot(files, target)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('name', UNSAFE_NAMES)
def test_package_files_rejects_unsafe_archive_members(name):
    with pytest.raises(ValueError, match='Unsafe portable source path'):
        package_files({name: SourceFile(b'attack', 0o644)})


@pytest.mark.parametrize('name', [
    'SKILL.md', 'references/guide.md', 'my skill/notes.txt', '日本語.md',
    'null.txt', 'NUL-notes.txt', 'COM10.txt', 'my file .txt',
])
def test_portable_source_names_remain_supported(name):
    validate_source_name(name)


@pytest.mark.skipif(os.name != 'posix', reason='POSIX permits Windows-special filenames')
@pytest.mark.parametrize('name', [r'..\outside.txt', 'notes.txt:payload', 'NUL', 'file.'])
def test_snapshot_rejects_windows_special_filenames(tmp_path, name):
    (tmp_path / name).write_bytes(b'attack')
    with pytest.raises(ValueError, match='Unsafe portable source path'):
        snapshot(tmp_path)


def test_package_stage_rejects_unsafe_archive_root(tmp_path):
    source = tmp_path / 'skill'
    source.mkdir()
    (source / 'SKILL.md').write_text('---\nname: skill\ndescription: Use when testing.\n---\nBody\n')
    ctx = CompilerContext(Skill.from_path(source), Path('NUL'), output_dir=tmp_path / 'dist')
    PackageStage().run(ctx)
    assert ctx.output_path is None
    assert any(f.rule == 'unsafe-source' for f in ctx.diagnostics)
    assert not list((tmp_path / 'dist').iterdir())


def test_package_stage_rejects_unsafe_cached_member(tmp_path: Path) -> None:
    source = tmp_path / 'skill'
    source.mkdir()
    (source / 'SKILL.md').write_text(
        '---\nname: skill\ndescription: Use when testing.\n---\nBody\n', encoding='utf-8')
    ctx = CompilerContext(Skill.from_path(source), source, output_dir=tmp_path / 'dist',
                          source_snapshot={r'..\outside.txt': SourceFile(b'attack', 0o644)})
    PackageStage().run(ctx)
    assert ctx.output_path is None
    assert any(f.rule == 'unsafe-source' for f in ctx.diagnostics)
    assert not list((tmp_path / 'dist').iterdir())


def test_copy_snapshot_preserves_valid_files(tmp_path):
    files = {'SKILL.md': SourceFile(b'main', 0o644),
             'references/guide.md': SourceFile(b'guide', 0o644)}
    target = tmp_path / 'copy'
    copy_snapshot(files, target)
    assert {name: (target / name).read_bytes() for name in files} == {
        name: item.data for name, item in files.items()}


def test_excluded_path_reporting_does_not_walk_junctions(tmp_path, monkeypatch):
    junction = tmp_path / 'linked-directory'
    junction.mkdir()
    (junction / 'credentials').write_bytes(b'synthetic')
    real_is_junction = Path.is_junction
    monkeypatch.setattr(Path, 'is_junction', lambda path: path == junction or real_is_junction(path))
    assert excluded_paths(tmp_path) == []


@pytest.mark.parametrize('traverse', [snapshot, excluded_paths])
def test_traversal_counts_empty_directories_globally(tmp_path, monkeypatch, traverse):
    from scripts import file_policy
    monkeypatch.setattr(file_policy, 'MAX_SOURCE_ENTRIES', 4)
    for parent in ('a', 'b'):
        (tmp_path / parent).mkdir()
        for child in ('c', 'd'):
            (tmp_path / parent / child).mkdir()
    with pytest.raises(ValueError, match='exceeds 4 entries'):
        traverse(tmp_path)


@pytest.mark.parametrize('traverse', [snapshot, excluded_paths])
def test_traversal_rejects_depth_overflow(tmp_path, monkeypatch, traverse):
    from scripts import file_policy
    monkeypatch.setattr(file_policy, 'MAX_SOURCE_DEPTH', 3)
    leaf = tmp_path / 'a' / 'b' / 'c'
    leaf.mkdir(parents=True)
    assert not traverse(tmp_path)
    (leaf / 'empty.txt').touch()
    with pytest.raises(ValueError, match='exceeds depth 3'):
        traverse(tmp_path)


@pytest.mark.parametrize('traverse', [snapshot, excluded_paths])
def test_traversal_bounds_scandir_consumption_before_sort(tmp_path, monkeypatch, traverse):
    from scripts import file_policy
    monkeypatch.setattr(file_policy, 'MAX_SOURCE_ENTRIES', 3)
    consumed = []
    class Entries:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            consumed.append('closed')
        def __iter__(self):
            while True:
                consumed.append('entry')
                # Overflow must be detected before sorting or inspecting names.
                yield object()
    monkeypatch.setattr(os, 'scandir', lambda directory: Entries())
    with pytest.raises(ValueError, match='exceeds 3 entries'):
        traverse(tmp_path)
    assert consumed == ['entry'] * 4 + ['closed']


@pytest.mark.parametrize('traverse', [snapshot, excluded_paths])
def test_traversal_counts_excluded_entries(tmp_path, monkeypatch, traverse):
    from scripts import file_policy
    monkeypatch.setattr(file_policy, 'MAX_SOURCE_ENTRIES', 2)
    for name in ('.env', 'credentials', 'private.key'):
        (tmp_path / name).touch()
    with pytest.raises(ValueError, match='exceeds 2 entries'):
        traverse(tmp_path)
