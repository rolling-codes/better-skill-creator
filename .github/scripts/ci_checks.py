"""Run every offline validator and summarize pytest/validator evidence for CI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import yaml

ROOT = Path(__file__).resolve().parents[2]
CHECKS = (
    ('structure', 'quick_validate', (0,)),
    ('lint', 'lint', (0, 2)),
    ('static-analysis', 'static_analysis', (0, 2)),
    ('source-rules', 'source_rules', (0,)),
    ('documentation', 'doc_sync', (0, 2)),
    ('claims', 'claims_check', (0, 2)),
    ('review', 'review_gate', (0, 2)),
)


def reviewer_hash_errors(record: dict, tracked: dict[str, str]) -> list[str]:
    """Check current reviewer claims too; the top-level manifest is insufficient."""
    errors = []
    prefix = 'skills/skill-creator/'
    maps = {'source_hashes', 'source_manifest', 'audited_sha256'}

    def visit(value: object) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key in maps:
                    if not isinstance(child, dict):
                        errors.append('Invalid reviewer hash map')
                        continue
                    for name, digest in child.items():
                        if not isinstance(name, str):
                            errors.append('Invalid reviewer source path')
                            continue
                        if ('\\' in name or ':' in name or
                                any(part in {'', '.', '..'} for part in name.split('/'))):
                            errors.append(f'Invalid reviewer source path: {name}')
                            continue
                        # Local raw artifacts are preserved separately, not shipped.
                        if name.startswith('runs/'):
                            continue
                        path = name if name in tracked else prefix + name
                        if path not in tracked:
                            errors.append(f'Untracked reviewer source claim: {name}')
                        elif digest != tracked[path]:
                            errors.append(f'Stale reviewer source claim: {name}')
                else:
                    visit(child)

    visit(record.get('independent_findings', []))
    visit(record.get('completion_adversary_report', {}))
    return errors


def check_reviewer_evidence(output: Path, *, root: Path = ROOT) -> int:
    """Validate reviewer declarations against tracked files without refreshing them."""
    try:
        names = subprocess.run(['git', 'ls-files', '-z'], cwd=root, check=True,
                               capture_output=True).stdout.decode('utf-8').split('\0')
        tracked = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                   for name in names if name}
        record = yaml.safe_load((root / 'skills/skill-creator/review.yaml').read_text(encoding='utf-8'))
        if not isinstance(record, dict):
            raise ValueError('Expected review record')
        errors = reviewer_hash_errors(record, tracked)
    except (OSError, ValueError, yaml.YAMLError, subprocess.SubprocessError):
        errors = ['Reviewer source claims could not be verified']
    output.mkdir(parents=True, exist_ok=True)
    (output / 'reviewer-evidence.json').write_text(
        json.dumps({'passed': not errors, 'errors': errors}, indent=2) + '\n', encoding='utf-8')
    for error in errors:
        print(error)
    print('Reviewer source claims:', 'FAILED' if errors else 'passed')
    return int(bool(errors))


def run_checks(output: Path, *, root: Path = ROOT) -> int:
    """Run independent checks even after failures; unexpected exit codes fail CI."""
    output.mkdir(parents=True, exist_ok=True)
    results = []
    for name, module, allowed in CHECKS:
        command = [sys.executable, '-m', 'scripts.' + module]
        if module not in {'doc_sync', 'claims_check'}:
            command.append('.')
        started = time.monotonic()
        code = None
        try:
            # Logs stream to Actions rather than being copied into report artifacts.
            code = subprocess.run(command, cwd=root / 'skills/skill-creator',
                                  timeout=120, check=False).returncode
            status = 'warning' if code == 2 and code in allowed else ('passed' if code in allowed else 'failed')
        except subprocess.TimeoutExpired:
            status = 'timed_out'
        except OSError:
            status = 'unavailable'
        result = {'name': name, 'status': status, 'exit_code': code,
                  'seconds': round(time.monotonic() - started, 3)}
        results.append(result)
        print(f"CI check {name}: {status}", flush=True)
    report = {'schema_version': 1, 'checks': results}
    (output / 'validators.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return int(any(item['status'] not in {'passed', 'warning'} for item in results))


def summarize(output: Path) -> str:
    """Show missing evidence explicitly; exclude captured test output and messages."""
    lines = ['## Offline CI evidence', '',
             '| Evidence | Result |', '| --- | --- |']
    junit = output / 'pytest.xml'
    try:
        tree = ET.parse(junit)
        cases = list(tree.getroot().iter('testcase'))
        failures = sum(case.find('failure') is not None for case in cases)
        errors = sum(case.find('error') is not None for case in cases)
        skipped = sum(case.find('skipped') is not None for case in cases)
        lines.append(f'| Tests | {len(cases)} collected; {failures} failed; {errors} errors; {skipped} skipped |')
        if not cases:
            lines.append('| Test evidence | INCOMPLETE: no test cases recorded |')
    except (OSError, ET.ParseError):
        lines.append('| Tests | INCOMPLETE: pytest report missing or unreadable |')
    try:
        report = json.loads((output / 'validators.json').read_text(encoding='utf-8'))
        by_name = {item['name']: item for item in report['checks']}
        for name, _, _ in CHECKS:
            item = by_name.get(name)
            status = item['status'] if item else 'NOT RUN'
            # Names come from the fixed registry, never untrusted report markup.
            status = status if status in {'passed', 'warning', 'failed', 'timed_out', 'unavailable'} else 'NOT RUN'
            lines.append(f'| {name} | {status} |')
    except (OSError, ValueError, KeyError, TypeError):
        lines.append('| Validators | INCOMPLETE: report missing or unreadable |')
    lines.extend(['', 'Warnings remain visible; unexpected exits and missing checks are not passes.',
                  'Download the CI evidence artifact for JUnit and validator results. Live model calls are excluded.', ''])
    text = '\n'.join(lines)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'summary.md').write_text(text, encoding='utf-8')
    return text


def main() -> int:
    """Dispatch offline checks or write the always-run GitHub summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['validators', 'reviewer-evidence', 'summary'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.mode == 'validators':
        return run_checks(args.output)
    if args.mode == 'reviewer-evidence':
        return check_reviewer_evidence(args.output)
    text = summarize(args.output)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with Path(summary).open('a', encoding='utf-8') as stream:
            stream.write(text)
    print(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
