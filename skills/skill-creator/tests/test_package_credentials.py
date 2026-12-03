"""Credential safeguards at public package and final archive boundaries."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sys
import zipfile

import pytest

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL))

from scripts.compiler_context import CompilerContext
from scripts.file_policy import SourceFile
from scripts.package_skill import package_skill
from scripts.stages.package_stage import PackageStage


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A real starter skill, kept outside the toolkit's review record."""
    root = tmp_path / 'release-notes'
    shutil.copytree(SKILL.parent.parent / 'examples/release-notes', root)
    return root


def _token() -> str:
    """Synthetic token shape; never a provider-issued credential."""
    return 'gh' + 'p_' + 'aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3kL6'


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16', 'utf-32'])
def test_public_packager_blocks_token_without_creating_or_overwriting_archive(
    source: Path, tmp_path: Path, record_passing_review, capsys, encoding: str,
) -> None:
    token = _token()
    (source / 'settings.txt').write_text('settings\n' + token, encoding=encoding)
    record_passing_review(source)
    output = tmp_path / 'dist'
    assert package_skill(source, output) is None
    assert not list(output.glob('*.skill'))
    diagnostic = capsys.readouterr().out
    assert 'credential-content-blocked' in diagnostic
    assert token not in diagnostic
    output.mkdir(exist_ok=True)
    existing = output / (source.name + '.skill')
    existing.write_bytes(b'preserve-existing-artifact')
    assert package_skill(source, output) is None
    assert existing.read_bytes() == b'preserve-existing-artifact'


def test_archive_stage_scans_captured_bytes_and_never_rereads_them(
    source: Path, tmp_path: Path,
) -> None:
    ctx = CompilerContext.create(source, tmp_path / 'dist')
    ctx.source_snapshot = {
        'SKILL.md': SourceFile((source / 'SKILL.md').read_bytes(), 0o644),
        'review.yaml': SourceFile(('note: ' + _token()).encode(), 0o644),
    }
    PackageStage().run(ctx)
    assert ctx.output_path is None
    assert any(f.rule == 'credential-content-blocked' for f in ctx.diagnostics)
    assert _token() not in json.dumps([asdict(f) for f in ctx.diagnostics])
    assert not list((tmp_path / 'dist').glob('*.skill'))


def test_warning_cap_cannot_hide_high_confidence_archive_match(source: Path, tmp_path: Path) -> None:
    ctx = CompilerContext.create(source, tmp_path / 'dist')
    ctx.source_snapshot = {
        'SKILL.md': SourceFile((source / 'SKILL.md').read_bytes(), 0o644),
        'many.txt': SourceFile(('password = syntheticPasswordValue\n' * 200).encode(), 0o644),
        'last.txt': SourceFile(_token().encode(), 0o644),
    }
    PackageStage().run(ctx)
    assert ctx.output_path is None
    assert any('last.txt:1' in f.message for f in ctx.diagnostics)


def test_public_packager_redacts_token_in_filename_and_content(
    source: Path, tmp_path: Path, record_passing_review, capsys,
) -> None:
    token = _token()
    (source / (token + '.txt')).write_text(token, encoding='utf-8')
    record_passing_review(source)
    assert package_skill(source, tmp_path / 'dist') is None
    output = capsys.readouterr().out
    assert 'credential-content-blocked' in output
    assert token not in output


@pytest.mark.parametrize('prefix', [b'\xff\xfe', b'\xfe\xff', b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff'])
def test_archive_stage_does_not_trust_binary_bom(source: Path, tmp_path: Path, prefix: bytes) -> None:
    ctx = CompilerContext.create(source, tmp_path / 'dist')
    ctx.source_snapshot = {
        'SKILL.md': SourceFile((source / 'SKILL.md').read_bytes(), 0o644),
        'asset.bin': SourceFile(prefix + _token().encode(), 0o644),
    }
    PackageStage().run(ctx)
    assert ctx.output_path is None
    assert any(f.rule == 'credential-content-blocked' for f in ctx.diagnostics)


def test_allowlist_omission_precedes_final_credential_guard(source: Path, tmp_path: Path) -> None:
    ctx = CompilerContext.create(source, tmp_path / 'dist')
    body = (source / 'SKILL.md').read_bytes()
    ctx.source_snapshot = {
        'SKILL.md': SourceFile(body, 0o644),
        'not-distributed.txt': SourceFile(_token().encode(), 0o644),
        'package-manifest.json': SourceFile(b'{"files": ["SKILL.md"]}', 0o644),
    }
    PackageStage().run(ctx)
    assert ctx.output_path is not None
    with zipfile.ZipFile(ctx.output_path) as archive:
        assert all('not-distributed' not in name for name in archive.namelist())
        assert all(_token().encode() not in archive.read(name) for name in archive.namelist())
