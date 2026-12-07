"""Failure reporting must preserve every independent CI check's result."""
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ci_checks', ROOT / '.github/scripts/ci_checks.py')
assert spec and spec.loader
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def test_reviewer_claims_accept_matching_repository_and_skill_relative_hashes():
    tracked = {'security_audit.py': 'a' * 64, 'skills/skill-creator/scripts/tool.py': 'b' * 64}
    record = {'independent_findings': [{'source_hashes': {'security_audit.py': 'a' * 64}}],
              'completion_adversary_report': {'source_identity': {'audited_sha256': {'scripts/tool.py': 'b' * 64}}}}
    assert ci.reviewer_hash_errors(record, tracked) == []


@pytest.mark.parametrize('field', ['source_hashes', 'source_manifest', 'audited_sha256'])
def test_reviewer_claims_reject_stale_embedded_hash_despite_current_top_manifest(field):
    record = {'source_manifest': {'security_audit.py': 'a' * 64},
              'independent_findings': [{'role': 'scope-adversary', field: {'security_audit.py': 'b' * 64}}]}
    assert ci.reviewer_hash_errors(record, {'security_audit.py': 'a' * 64}) == [
        'Stale reviewer source claim: security_audit.py']


def test_reviewer_claims_distinguish_local_raw_artifacts_from_unknown_source():
    record = {'completion_adversary_report': {'source_hashes': {
        'runs/raw.json': 'a' * 64, '../outside.py': 'b' * 64}}}
    assert ci.reviewer_hash_errors(record, {}) == ['Invalid reviewer source path: ../outside.py']


@pytest.mark.parametrize('path', ['runs/../security_audit.py', 'runs/./raw.json',
    '/absolute.py', 'runs//raw.json', 'runs\\raw.json', 'C:/source.py'])
def test_local_artifact_exemption_cannot_hide_noncanonical_source_claim(path):
    errors = ci.reviewer_hash_errors({'independent_findings': [{'source_hashes': {path: 'bad'}}]}, {})
    assert errors == [f'Invalid reviewer source path: {path}']


@pytest.mark.parametrize('hashes', [None, [], {'security_audit.py': None}, {12: 'x'}])
def test_malformed_reviewer_hash_claims_fail_closed(hashes):
    assert ci.reviewer_hash_errors({'independent_findings': [{'source_hashes': hashes}]},
                                   {'security_audit.py': 'a' * 64})


def test_failed_validator_does_not_hide_later_results(tmp_path, monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        code = 1 if len(calls) == 1 else (2 if len(calls) == 2 else 0)
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(ci.subprocess, 'run', run)
    assert ci.run_checks(tmp_path) == 1
    checks = json.loads((tmp_path / 'validators.json').read_text(encoding='utf-8'))['checks']
    assert len(calls) == len(ci.CHECKS)
    assert [item['status'] for item in checks[:3]] == ['failed', 'warning', 'passed']


@pytest.mark.parametrize('failure', [124, -9, subprocess.TimeoutExpired('test', 120), OSError('unavailable')])
def test_unexpected_exits_timeouts_and_launch_errors_fail(tmp_path, monkeypatch, failure):
    def run(command, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(command, failure)

    monkeypatch.setattr(ci.subprocess, 'run', run)
    assert ci.run_checks(tmp_path) == 1
    checks = json.loads((tmp_path / 'validators.json').read_text(encoding='utf-8'))['checks']
    assert len(checks) == len(ci.CHECKS)
    assert all(item['status'] not in {'passed', 'warning'} for item in checks)


def test_summary_counts_failures_errors_skips_without_copying_captured_output(tmp_path):
    (tmp_path / 'pytest.xml').write_text('''<testsuites><testsuite>
      <testcase name="ok"/><testcase name="fail"><failure>private fixture data</failure></testcase>
      <testcase name="err"><error>private fixture data</error></testcase>
      <testcase name="skip"><skipped/></testcase></testsuite></testsuites>''', encoding='utf-8')
    (tmp_path / 'validators.json').write_text(json.dumps({'checks': [
        {'name': 'structure', 'status': 'passed'}, {'name': 'lint', 'status': 'warning'}]}), encoding='utf-8')
    text = ci.summarize(tmp_path)
    assert '4 collected; 1 failed; 1 errors; 1 skipped' in text
    assert '| lint | warning |' in text
    assert '| review | NOT RUN |' in text
    assert 'private fixture data' not in text


@pytest.mark.parametrize('contents', [None, '<invalid', '<testsuites/>'])
def test_missing_corrupt_or_empty_test_evidence_is_never_reported_clean(tmp_path, contents):
    if contents is not None:
        (tmp_path / 'pytest.xml').write_text(contents, encoding='utf-8')
    assert 'INCOMPLETE' in ci.summarize(tmp_path)


def test_matrix_preserves_failures_and_always_uploads_evidence():
    workflow = yaml.safe_load((ROOT / '.github/workflows/test.yml').read_text(encoding='utf-8'))
    job = workflow['jobs']['test']
    assert job['strategy']['fail-fast'] is False
    assert set(job['strategy']['matrix']['python-version']) >= {'3.12', '3.13'}
    steps = job['steps']
    assert any('--junitxml=' in step.get('run', '') for step in steps)
    upload = next(step for step in steps if step.get('name') == 'Upload test and validator evidence')
    assert upload['if'] == 'always()'
    validators = next(step for step in steps if step.get('name') == 'Validate skill wiring (offline, errors-only)')
    assert validators['if'] == '${{ !cancelled() }}'
    assert 'continue-on-error' not in validators
