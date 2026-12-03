"""Release approvals require executable, source-bound evidence from both runners."""
import importlib.util
import json
import hashlib
import subprocess
from pathlib import Path
import zipfile

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_evidence', ROOT / '.github/scripts/release_evidence.py')
assert spec and spec.loader
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


@pytest.mark.parametrize('mutation', [None, 'incomplete', 'framework', 'independent_audit_complete',
                                      'human_adjudication_complete', 'id', 'source_commit', 'source_digest',
                                      'control_digest', 'suite_sha256', 'license_sha256', 'audit_cases'])
def test_publication_requires_complete_study_from_release_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str | None
) -> None:
    import sys
    sys.path.insert(0, str(ROOT / 'skills/skill-creator'))
    from scripts import improvement_study

    source = evidence.identity(ROOT)
    source['clean'] = True
    actual = {'framework': source, 'independent_audit_complete': True, 'human_adjudication_complete': True}
    manifest = json.loads(subprocess.check_output(
        ['git', 'show', 'HEAD:studies/v381/manifest.json'], cwd=ROOT))
    for skill in manifest['skills']:
        for field in ('source_path', 'suite_path', 'license_path', 'control_path'):
            skill[field] = f"prepared/{skill['id']}/{field}"
    failure = None
    if mutation in actual:
        actual.pop(mutation)
        failure = 'complete, matching live study'
    elif mutation == 'incomplete':
        failure = 'complete, matching live study'
    elif mutation is not None:
        manifest['skills'][0][mutation] = 'substituted'
        failure = 'committed v3.8.1 corpus'

    actual['corpus'] = improvement_study.corpus_identity(manifest)
    monkeypatch.setattr(improvement_study, 'verify',
                        lambda path: {'status': 'incomplete' if mutation == 'incomplete' else 'passed'})
    monkeypatch.setattr(improvement_study, 'report', lambda path: actual)
    if failure is None:
        assert evidence.verify_study(tmp_path, source) == actual
    else:
        with pytest.raises(ValueError, match=failure):
            evidence.verify_study(tmp_path, source)


def report_fixture(tmp_path):
    source = {'commit': 'a' * 40, 'tree': 'b' * 40, 'clean': True}
    junit = tmp_path / 'junit.xml'
    junit.write_text('<testsuites><testsuite>' + ''.join(
        f'<testcase classname="tests.{patterns[0]}"/>' for patterns in evidence.COMPONENTS.values()
    ) + '</testsuite></testsuites>', encoding='utf-8')
    archive = tmp_path / 'archive-verification.json'
    package = tmp_path / 'archive' / 'skill-creator.skill'
    package.parent.mkdir()
    members = {'SKILL.md': b'---\nname: skill-creator\ndescription: fixture\n---\n', 'skill.yaml': b'name: skill-creator\n'}
    members['review.yaml'] = yaml.safe_dump({'completion_gate_status': 'passed', 'source_manifest': {
        name: hashlib.sha256(data).hexdigest() for name, data in members.items()}}).encode()
    with zipfile.ZipFile(package, 'w') as output:
        for name, data in members.items():
            output.writestr('skill-creator/' + name, data)
    archive.write_text(json.dumps({'status': 'passed', 'files': 3, 'sha256': evidence.digest(package)}), encoding='utf-8')
    commands = []
    artifacts = {'junit.xml': evidence.digest(junit), 'archive-verification.json': evidence.digest(archive),
                 'archive/skill-creator.skill': evidence.digest(package)}
    for name, command in evidence.commands(ROOT, tmp_path):
        log = tmp_path / (name + '.log')
        log.write_text('recorded execution', encoding='utf-8')
        hashed = evidence.digest(log)
        artifacts[log.name] = hashed
        commands.append({'name': name, 'command': command, 'exit_code': 0, 'log': log.name, 'log_sha256': hashed})
    report = {'schema_version': 1, 'status': 'passed', 'runner': 'codex', 'source': source,
              'acceptance_sha256': 'suite', 'source_unchanged': True, 'commands': commands,
              'components': evidence.coverage(junit),
              'artifacts': artifacts}
    path = tmp_path / 'report.json'
    path.write_text(json.dumps(report), encoding='utf-8')
    return path, source, report


def test_valid_execution_artifacts_are_verified(tmp_path):
    path, source, _ = report_fixture(tmp_path)
    assert evidence.verify_report(path, source, 'suite')['status'] == 'passed'


@pytest.mark.parametrize('change', ['source', 'acceptance', 'empty', 'failed', 'component', 'artifact', 'receipt'])
def test_stale_missing_or_contradictory_evidence_blocks_release(tmp_path, change):
    path, source, report = report_fixture(tmp_path)
    if change == 'source':
        report['source']['commit'] = 'c' * 40
        source = dict(source, commit='a' * 40)
    elif change == 'acceptance':
        report['acceptance_sha256'] = 'other'
    elif change == 'empty':
        report = {'status': 'passed', 'runner': 'claude'}
    elif change == 'failed':
        report['commands'][0]['exit_code'] = 1
    elif change == 'component':
        report['components']['improvement']['executed'] = 0
    elif change == 'artifact':
        (tmp_path / 'tests.log').write_text('altered', encoding='utf-8')
    elif change == 'receipt':
        report['commands'][0]['log_sha256'] = 'wrong'
    path.write_text(json.dumps(report), encoding='utf-8')
    with pytest.raises(ValueError):
        evidence.verify_report(path, source, 'suite')


def test_skipped_component_is_not_a_test_pass(tmp_path):
    junit = tmp_path / 'junit.xml'
    junit.write_text('<testsuites><testsuite><testcase classname="tests.test_improve_skill">'
                     '<skipped/></testcase></testsuite></testsuites>', encoding='utf-8')
    assert evidence.coverage(junit)['improvement'] == {'executed': 0, 'skipped': 1, 'passed': False}


def test_run_refuses_uncommitted_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, 'identity', lambda root: {'clean': False})
    with pytest.raises(ValueError, match='Freeze'):
        evidence.run(tmp_path, tmp_path / 'report', 'codex', 'test')
    assert not (tmp_path / 'report').exists()


@pytest.mark.parametrize('kind', ['empty-junit', 'failed-junit', 'archive-failed', 'archive-hash', 'command'])
def test_contradictory_artifacts_cannot_claim_pass(tmp_path, kind):
    path, source, report = report_fixture(tmp_path)
    if kind in {'empty-junit', 'failed-junit'}:
        junit = tmp_path / 'junit.xml'
        junit.write_text('<testsuites/>' if kind == 'empty-junit' else
                         '<testsuites><testcase classname="test_improve_skill"><failure/></testcase></testsuites>', encoding='utf-8')
        report['artifacts']['junit.xml'] = evidence.digest(junit)
    elif kind.startswith('archive'):
        archive = tmp_path / 'archive-verification.json'
        record = json.loads(archive.read_text(encoding='utf-8'))
        record['status' if kind == 'archive-failed' else 'sha256'] = 'wrong'
        archive.write_text(json.dumps(record), encoding='utf-8')
        report['artifacts']['archive-verification.json'] = evidence.digest(archive)
    else:
        report['commands'][0]['command'] = ['python', '-c', 'print("passed")']
    path.write_text(json.dumps(report), encoding='utf-8')
    with pytest.raises(ValueError):
        evidence.verify_report(path, source, 'suite')
