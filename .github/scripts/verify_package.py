"""Verify the actual built archive, independently of the packaging driver."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import sys
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'skills/skill-creator'))
from scripts.credential_scan import scan_credentials
from scripts.file_policy import MAX_FILE_BYTES, MAX_TREE_BYTES, SourceFile, defensive_path, excluded


class VerificationError(ValueError):
    """A safe, actionable verification failure containing no source excerpts."""


def verify(archive: Path) -> dict:
    """Reject unsafe names, stale source binding, corruption, or blocked content."""
    files: dict[str, SourceFile] = {}
    total = 0
    prefix = None
    with zipfile.ZipFile(archive) as package:
        for item in package.infolist():
            name = item.filename
            path = PurePosixPath(name)
            view = defensive_path(name)
            if ('\\' in name or path.is_absolute() or PureWindowsPath(name).drive
                    or '..' in view.split('/') or view.startswith('/')
                    or any(part in {'', '.', '..'} or ':' in part for part in name.split('/'))
                    or len(path.parts) < 2):
                raise VerificationError('Archive contains an unsafe entry name')
            if prefix is None:
                prefix = path.parts[0]
                if prefix != archive.stem or excluded(Path(prefix)):
                    raise VerificationError('Archive root does not match the expected skill name')
            if path.parts[0] != prefix:
                raise VerificationError('Archive must contain one skill root')
            relative = '/'.join(path.parts[1:])
            if relative in files:
                raise VerificationError('Archive contains duplicate entries')
            mode = item.external_attr >> 16
            if item.is_dir() or stat.S_IFMT(mode) not in {0, stat.S_IFREG} or item.flag_bits & 1:
                raise VerificationError('Archive contains links, directories, special files, or encryption')
            if excluded(Path(relative)):
                raise VerificationError('Archive contains an excluded source path')
            total += item.file_size
            if item.file_size > MAX_FILE_BYTES or total > MAX_TREE_BYTES:
                raise VerificationError('Archive exceeds source size limits')
            with package.open(item) as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) != item.file_size or len(data) > MAX_FILE_BYTES:
                raise VerificationError('Archive entry size does not match its contents')
            files[relative] = SourceFile(data, stat.S_IMODE(mode))
    if not {'SKILL.md', 'skill.yaml', 'review.yaml'} <= files.keys():
        raise VerificationError('Archive lacks toolkit metadata or review evidence')
    review = yaml.safe_load(files['review.yaml'].data)
    if (not isinstance(review, dict) or review.get('completion_gate_status') != 'passed'
            or not isinstance(review.get('source_manifest'), dict)):
        raise VerificationError('Archive lacks a passed source-bound review')
    for name, item in files.items():
        if name != 'review.yaml' and review['source_manifest'].get(name) != hashlib.sha256(item.data).hexdigest():
            raise VerificationError('Archive contents differ from reviewed source bytes')
    if scan_credentials(files, high_confidence_only=True).findings:
        raise VerificationError('Archive contains blocked credential-shaped content')
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'schema_version': 1, 'status': 'passed', 'sha256': digest,
            'files': len(files), 'uncompressed_bytes': total, 'source_sha': os.environ.get('GITHUB_SHA')}


def main() -> int:
    """Write concise evidence even when archive verification fails."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify(args.archive)
    except VerificationError as exc:
        report = {'schema_version': 1, 'status': 'failed', 'error': str(exc)}
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, yaml.YAMLError):
        report = {'schema_version': 1, 'status': 'failed',
                  'error': 'Archive verification failed; inspect package inputs and CI logs locally.'}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return int(report['status'] != 'passed')


if __name__ == '__main__':
    raise SystemExit(main())
