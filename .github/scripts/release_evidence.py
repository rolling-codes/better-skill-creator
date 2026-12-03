"""Execute and verify independent Codex/Claude release evidence, outside source."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = {
    'reproducible-study': ('test_improvement_study', 'test_study_receipts'),
    'inspection-learning': ('test_inspect_skill', 'test_learn_from_skill'),
    'improvement': ('test_improve_skill',),
    'generators': ('test_specialty_generators', 'test_spec_archetype'),
    'analysis-compiler': ('test_pipeline', 'test_lint', 'test_static_analysis'),
    'runtime': ('test_run_eval', 'test_process_output_limits'),
    'grading-comparisons': ('test_authoring_eval', 'test_aggregate_benchmark', 'test_skill_test_grader'),
    'viewer': ('test_generate_review',),
    'review-evidence': ('test_review_gate', 'test_release_evidence'),
    'packaging-ci': ('test_package_credentials', 'test_ci_package', 'test_ci_checks'),
    'security': ('test_security_corpus', 'test_security_boundaries', 'test_credential_scan'),
}


def digest(path: Path) -> str:
    """Hash an artifact without loading it all into memory."""
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(root: Path) -> dict:
    """Bind attestations to the full Git tree, not just bundled skill sources."""
    def git(*args: str) -> str:
        return subprocess.check_output(['git', *args], cwd=root, text=True, encoding='utf-8').strip()
    return {'commit': git('rev-parse', 'HEAD'), 'tree': git('rev-parse', 'HEAD^{tree}'),
            'clean': not bool(git('status', '--porcelain', '--untracked-files=normal'))}


def acceptance_digest(root: Path) -> str:
    """Bind evidence to the acceptance runner and component registry itself."""
    return digest(root / '.github/scripts/release_evidence.py')


def commands(root: Path, output: Path) -> list[tuple[str, list[str]]]:
    """Construct trusted commands; supplied skills cannot contribute shell text."""
    python = sys.executable
    return [
        ('tests', [python, '-m', 'pytest', 'skills/skill-creator/tests/', 'tests/', '-q', '-ra',
                   '--junitxml=' + str(output / 'junit.xml'), '--basetemp=' + str(output / 'pytest-temp')]),
        ('validators', [python, '.github/scripts/ci_checks.py', 'validators', '--output', str(output / 'validators')]),
        ('types', [python, '-m', 'pyright', '--project', '.']),
        ('doctor', [python, 'bsc.py', 'doctor', '--runs-dir', str(output / 'doctor')]),
        ('example', [python, 'bsc.py', 'check', 'examples/release-notes', '--runs-dir', str(output / 'example')]),
        ('package', [python, 'bsc.py', 'package', 'skills/skill-creator', '--output', str(output / 'archive'),
                     '--runs-dir', str(output / 'package')]),
        ('archive', [python, '.github/scripts/verify_package.py', str(output / 'archive/skill-creator.skill'),
                     '--report', str(output / 'archive-verification.json')]),
        ('plugin', [shutil.which('claude') or 'claude', 'plugin', 'validate', '.']),
    ]


def coverage(junit: Path) -> dict:
    """Mandatory components need executed assertions; skipped cases are not evidence."""
    cases = list(ET.parse(junit).getroot().iter('testcase'))
    result = {}
    for component, patterns in COMPONENTS.items():
        selected = [case for case in cases if any(pattern in case.get('classname', '') for pattern in patterns)]
        executed = [case for case in selected if case.find('skipped') is None]
        result[component] = {'executed': len(executed), 'skipped': len(selected) - len(executed),
                             'passed': bool(executed) and all(case.find('failure') is None and case.find('error') is None
                                                             for case in executed)}
    return result


def run(root: Path, output: Path, runner: str, model: str) -> dict:
    """Run the acceptance commands once, recording immutable command receipts."""
    source = identity(root)
    if not source['clean']:
        raise ValueError('Freeze and commit all source changes before release verification')
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    records = []
    environment = dict(os.environ, BSC_CORPUS_REPORT=str(output / 'security-corpus.json'))
    for name, command in commands(root, output):
        started = time.monotonic()
        logfile = output / (name + '.log')
        code = None
        with logfile.open('wb') as stream:
            try:
                code = subprocess.run(command, cwd=root, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=900, check=False, env=environment).returncode
            except (OSError, subprocess.TimeoutExpired) as exc:
                stream.write(('Runner failure: ' + type(exc).__name__).encode())
        records.append({'name': name, 'command': command, 'exit_code': code,
                        'seconds': round(time.monotonic() - started, 3),
                        'log': logfile.name, 'log_sha256': digest(logfile)})
        print(f'{runner}: {name}: {code}', flush=True)
    try:
        components = coverage(output / 'junit.xml')
    except (OSError, ValueError, ET.ParseError):
        components = {}
    artifacts = {path.relative_to(output).as_posix(): digest(path)
                 for path in output.rglob('*') if path.is_file() and 'pytest-temp' not in path.parts}
    unchanged = identity(root) == source
    report = {'schema_version': 1, 'runner': runner, 'model': model,
              'created_at': datetime.now(timezone.utc).isoformat(), 'source': source,
              'acceptance_sha256': acceptance_digest(root), 'python': platform.python_version(),
              'platform': platform.platform(), 'commands': records, 'components': components,
              'artifacts': artifacts, 'source_unchanged': unchanged,
              'status': 'passed' if unchanged and len(components) == len(COMPONENTS)
                        and all(item['passed'] for item in components.values())
                        and all(item['exit_code'] == 0 for item in records) else 'incomplete',
              'limitations': ['Runner labels and transcripts provide auditable local provenance, not cryptographic identity.']}
    (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def verify_report(path: Path, expected: dict, acceptance: str) -> dict:
    """Reject empty, stale, altered, incomplete, or hand-written approval-only records."""
    report = json.loads(path.read_text(encoding='utf-8'))
    if (report.get('schema_version') != 1 or report.get('status') != 'passed'
            or report.get('source') != expected or not expected['clean']
            or report.get('acceptance_sha256') != acceptance or not report.get('source_unchanged')):
        raise ValueError('Release evidence is stale or incomplete')
    records = report.get('commands', [])
    expected_commands = commands(ROOT, path.parent.resolve())
    if len(records) != len(expected_commands) or {item.get('name') for item in records} != {name for name, _ in expected_commands}:
        raise ValueError('Required command receipts are missing')
    by_name = {item['name']: item for item in records}
    if any(by_name[name].get('command') != command for name, command in expected_commands):
        raise ValueError('Command receipts differ from the frozen acceptance commands')
    if any(item.get('exit_code') != 0 for item in records):
        raise ValueError('A required command failed')
    if set(report.get('components', {})) != set(COMPONENTS) or not all(
            item.get('passed') and item.get('executed', 0) > 0 for item in report['components'].values()):
        raise ValueError('Mandatory component verification is missing')
    artifacts = report.get('artifacts', {})
    if not artifacts or 'junit.xml' not in artifacts or 'archive-verification.json' not in artifacts:
        raise ValueError('Required execution artifacts are missing')
    base = path.parent.resolve()
    for name, expected_hash in artifacts.items():
        target = (base / name).resolve()
        if not target.is_relative_to(base) or not target.is_file() or digest(target) != expected_hash:
            raise ValueError('Execution artifact is missing or altered')
    for receipt in records:
        if artifacts.get(receipt.get('log')) != receipt.get('log_sha256'):
            raise ValueError('Command log does not match its receipt')
    actual_coverage = coverage(base / 'junit.xml')
    if actual_coverage != report['components'] or not all(row['passed'] for row in actual_coverage.values()):
        raise ValueError('Declared coverage differs from actual executed tests')
    cases = list(ET.parse(base / 'junit.xml').getroot().iter('testcase'))
    if not cases or any(case.find('failure') is not None or case.find('error') is not None for case in cases):
        raise ValueError('Test artifacts contain failures or no executions')
    archive_report = json.loads((base / 'archive-verification.json').read_text(encoding='utf-8'))
    canonical = 'archive/skill-creator.skill'
    if (archive_report.get('status') != 'passed' or archive_report.get('files', 0) < 1
            or archive_report.get('sha256') != artifacts.get(canonical)):
        raise ValueError('Archive verification is missing, failed, or inconsistent')
    spec = importlib.util.spec_from_file_location('release_archive_verifier', ROOT / '.github/scripts/verify_package.py')
    if spec is None or spec.loader is None:
        raise ValueError('Archive verifier unavailable')
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    actual_archive = verifier.verify(base / canonical)
    if any(actual_archive[key] != archive_report.get(key) for key in ('sha256', 'files')):
        raise ValueError('Archive evidence differs from actual verified archive bytes')
    return report


def verify_study(path: Path, source: dict) -> dict:
    """Require replayable pilot evidence from the same frozen release source."""
    sys.path.insert(0, str(ROOT / 'skills/skill-creator'))
    from scripts.improvement_study import report, verify

    result = verify(path)
    actual = report(path)
    if (result.get('status') != 'passed' or actual.get('framework') != source
            or actual.get('independent_audit_complete') is not True
            or actual.get('human_adjudication_complete') is not True):
        raise ValueError('The frozen release lacks a complete, matching live study')
    expected = json.loads(subprocess.check_output(
        ['git', 'show', f"{source['commit']}:studies/v381/manifest.json"], cwd=ROOT))
    measured = json.loads((path / 'study-input.json').read_text(encoding='utf-8'))['manifest']
    def logical_manifest(value: dict) -> dict:
        normalized = json.loads(json.dumps(value))
        for skill in normalized['skills']:
            for field in ('source_path', 'control_path', 'suite_path', 'license_path'):
                skill[field] = '<storage path; content bound by digest>'
        return normalized
    if logical_manifest(measured) != logical_manifest(expected):
        raise ValueError('Study measured a different corpus from the committed release pilot')
    return actual


def main() -> int:
    """Run one agent's checks or gate release readiness on both independent passes."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    runner = sub.add_parser('run')
    runner.add_argument('--runner', choices=['codex', 'claude'], required=True)
    runner.add_argument('--model', required=True)
    runner.add_argument('--output', type=Path, required=True)
    gate = sub.add_parser('gate')
    gate.add_argument('--codex', type=Path, required=True)
    gate.add_argument('--claude', type=Path, required=True)
    publish_gate = sub.add_parser('publish-gate')
    publish_gate.add_argument('--codex', type=Path, required=True)
    publish_gate.add_argument('--claude', type=Path, required=True)
    publish_gate.add_argument('--study', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.mode == 'run':
            report = run(ROOT, args.output, args.runner, args.model)
            return int(report['status'] != 'passed')
        source = identity(ROOT)
        acceptance = acceptance_digest(ROOT)
        codex = verify_report(args.codex, source, acceptance)
        claude = verify_report(args.claude, source, acceptance)
        if args.mode == 'publish-gate':
            verify_study(args.study, source)
        if codex.get('runner') != 'codex' or claude.get('runner') != 'claude' or args.codex.resolve() == args.claude.resolve():
            raise ValueError('Separate Codex and Claude executions are required')
        canonical = 'archive/skill-creator.skill'
        if (not codex['artifacts'].get(canonical)
                or codex['artifacts'][canonical] != claude['artifacts'].get(canonical)):
            raise ValueError('Both runners must verify the same canonical archive bytes')
        print('Dual-agent release evidence: passed')
        return 0
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, subprocess.SubprocessError) as exc:
        print('Release evidence: ' + type(exc).__name__ + '; inspect local evidence', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
