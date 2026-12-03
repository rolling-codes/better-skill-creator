"""Exercise archive verification against real zip bytes and hostile mutations."""
import hashlib
import importlib.util
from pathlib import Path
import zipfile

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_package', ROOT / '.github/scripts/verify_package.py')
assert spec and spec.loader
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def archive(tmp_path, *, extra=None, override=None):
    files = {'SKILL.md': b'---\nname: example\n---\nSafe instructions.\n',
             'skill.yaml': b'name: example\nversion: 1.0.0\n'}
    files.update(extra or {})
    record = {'completion_gate_status': 'passed', 'source_manifest': {
        name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    files['review.yaml'] = yaml.safe_dump(record).encode()
    files.update(override or {})
    target = tmp_path / 'example.skill'
    with zipfile.ZipFile(target, 'w') as output:
        for name, data in files.items():
            entry = zipfile.ZipInfo('example/' + name)
            entry.external_attr = 0o100644 << 16
            output.writestr(entry, data)
    return target


def test_valid_archive_reports_content_digest_and_source_identity(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_SHA', 'a' * 40)
    target = archive(tmp_path)
    result = verifier.verify(target)
    assert result['status'] == 'passed'
    assert result['files'] == 3
    assert result['source_sha'] == 'a' * 40
    assert result['sha256'] == hashlib.sha256(target.read_bytes()).hexdigest()


@pytest.mark.parametrize('name', ['../outside.txt', '/outside.txt', '..%2foutside.txt',
                                   'C:/outside.txt', 'back\\slash.txt', '.env', 'runs/report.md'])
def test_unsafe_or_excluded_archive_entries_are_rejected(tmp_path, name):
    with pytest.raises(ValueError):
        verifier.verify(archive(tmp_path, extra={name: b'not distributed'}))


def test_stale_review_binding_is_rejected(tmp_path):
    with pytest.raises(ValueError, match='reviewed source'):
        verifier.verify(archive(tmp_path, override={'SKILL.md': b'tampered'}))


def test_unexpected_top_level_directory_is_rejected(tmp_path):
    target = archive(tmp_path)
    renamed = tmp_path / 'different.skill'
    target.rename(renamed)
    with pytest.raises(ValueError, match='expected skill name'):
        verifier.verify(renamed)


def test_blocked_content_is_rejected_even_with_matching_review_hash(tmp_path):
    value = ('gh' + 'p_' + 'Ab19' * 9).encode()
    with pytest.raises(ValueError, match='credential'):
        verifier.verify(archive(tmp_path, extra={'settings.txt': value}))


def test_duplicate_member_is_rejected(tmp_path):
    target = archive(tmp_path)
    with pytest.warns(UserWarning, match='Duplicate'):
        with zipfile.ZipFile(target, 'a') as output:
            output.writestr('example/SKILL.md', b'duplicate')
    with pytest.raises(ValueError, match='duplicate'):
        verifier.verify(target)


def test_symlink_member_is_rejected(tmp_path):
    target = archive(tmp_path)
    with zipfile.ZipFile(target, 'a') as output:
        entry = zipfile.ZipInfo('example/linked.txt')
        entry.external_attr = 0o120777 << 16
        output.writestr(entry, b'/outside')
    with pytest.raises(ValueError, match='links'):
        verifier.verify(target)


def test_size_bound_is_checked_before_decompression(tmp_path, monkeypatch):
    target = archive(tmp_path)
    monkeypatch.setattr(verifier, 'MAX_FILE_BYTES', 1)
    with pytest.raises(ValueError, match='size limits'):
        verifier.verify(target)


def test_corrupt_zip_fails(tmp_path):
    target = tmp_path / 'broken.skill'
    target.write_bytes(b'not a zip archive')
    with pytest.raises(zipfile.BadZipFile):
        verifier.verify(target)


def test_corrupted_member_crc_is_checked(tmp_path):
    target = archive(tmp_path)
    data = target.read_bytes()
    assert b'Safe instructions.' in data
    target.write_bytes(data.replace(b'Safe instructions.', b'Evil instructions.', 1))
    with pytest.raises(zipfile.BadZipFile):
        verifier.verify(target)


@pytest.mark.parametrize('record', [b'null', b'completion_gate_status: not_run\n',
                                     b'completion_gate_status: passed\nsource_manifest: []\n'])
def test_missing_or_unpassed_review_is_rejected(tmp_path, record):
    with pytest.raises(ValueError, match='passed source-bound review'):
        verifier.verify(archive(tmp_path, override={'review.yaml': record}))


def test_failed_cli_writes_actionable_safe_report(tmp_path, monkeypatch, capsys):
    import json
    target = archive(tmp_path, override={'SKILL.md': b'tampered'})
    report = tmp_path / 'evidence' / 'archive.json'
    monkeypatch.setattr(verifier.sys, 'argv', ['verify_package', str(target), '--report', str(report)])
    assert verifier.main() == 1
    result = json.loads(report.read_text(encoding='utf-8'))
    assert result['status'] == 'failed'
    assert result['error'] == 'Archive contents differ from reviewed source bytes'
    assert 'tampered' not in capsys.readouterr().out
