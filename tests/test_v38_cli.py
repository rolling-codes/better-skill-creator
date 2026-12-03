"""Exercise public feature commands without running any model or target script."""
import importlib.util
import json
from pathlib import Path
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('v38_bsc', ROOT / 'bsc.py')
assert spec and spec.loader
bsc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsc)


@pytest.fixture
def skill(tmp_path):
    path = tmp_path / 'source'
    path.mkdir()
    (path / 'SKILL.md').write_text('---\nname: concise-summary\ndescription: Summarize a supplied passage when asked; not translation.\n---\n# Summarize\nReturn a Summary heading and one sentence.\n', encoding='utf-8')
    return path


def result(reports):
    return json.loads(next(reports.glob('*/results.json')).read_text(encoding='utf-8'))


def test_inspect_external_skill_without_toolkit_manifest(skill, tmp_path):
    reports = tmp_path / 'reports'
    original = (skill / 'SKILL.md').read_bytes()
    assert bsc.main(['inspect', str(skill), '--runs-dir', str(reports)]) == 0
    report = result(reports)['inspection']
    assert report['source']['digest']
    assert report['behavior']['status'] == 'untested'
    assert report['declared']['name'] == 'concise-summary'
    assert (skill / 'SKILL.md').read_bytes() == original
    assert list(skill.iterdir()) == [skill / 'SKILL.md']


def test_improvement_preview_does_not_invoke_claude(skill, tmp_path, monkeypatch):
    import scripts.improve_skill as engine
    monkeypatch.setattr(engine, 'call_claude_text', lambda *a, **k: pytest.fail('preview dispatched a model'))
    reports = tmp_path / 'reports'
    assert bsc.main(['improve', str(skill), '--runs-dir', str(reports)]) == 0
    assert result(reports)['improvement']['status'] in {'preview', 'pending_review'}


@pytest.mark.parametrize('archetype', ['mcp-integration', 'content-writing', 'code-review', 'workflow-orchestration'])
def test_public_specialty_scaffold_is_explicitly_incomplete(tmp_path, archetype):
    reports = tmp_path / 'reports'
    assert bsc.main(['new', 'sample', '--archetype', archetype,
                     '--output', str(tmp_path / 'generated'), '--runs-dir', str(reports)]) == 0
    report = result(reports)
    assert report['scaffold_status'] == 'incomplete'
    assert Path(report['artifact'], 'SKILL.md').is_file()


def test_unknown_specialty_never_falls_back(tmp_path):
    reports = tmp_path / 'reports'
    assert bsc.main(['new', 'sample', '--archetype', 'typo', '--output', str(tmp_path / 'generated'),
                     '--runs-dir', str(reports)]) == 1
    assert not (tmp_path / 'generated/sample').exists()


def test_public_new_from_spec_uses_requested_specialty(tmp_path):
    from scripts.spec import SkillSpec
    specs = tmp_path / 'specifications'
    specs.mkdir()
    spec = SkillSpec('code-audit', 'Reviews code against a declared rubric.', ['code'], ['findings'],
                     ['read only'], [], [{'input': 'code', 'output': 'finding'}], ['inspect'],
                     archetype='code-review', outcome='An evidence-backed review.', entailments=['read code'])
    spec.write(specs)
    reports = tmp_path / 'reports'
    assert bsc.main(['new', '--from-spec', str(specs / 'spec.yaml'), '--output', str(tmp_path / 'output'),
                     '--runs-dir', str(reports)]) == 0
    assert Path(result(reports)['artifact'], 'references/review-rubric.md').is_file()


def test_learning_without_provenance_remains_pending(skill, tmp_path):
    target = tmp_path / 'target'
    shutil.copytree(skill, target)
    gap = tmp_path / 'gap.json'
    gap.write_text(json.dumps({'id': 'clarity', 'description': 'Output needs clearer structure',
                               'criterion': 'A Summary heading appears'}), encoding='utf-8')
    reports = tmp_path / 'reports'
    assert bsc.main(['learn', str(skill), '--target', str(target), '--gap', str(gap), '--runs-dir', str(reports)]) == 0
    learning = result(reports)['learning']
    assert learning['decision'] == 'pending_evidence'
    assert learning['changes_applied'] is False


@pytest.mark.parametrize('command', ['inspect', 'improve'])
def test_reports_cannot_mutate_the_inspected_source(skill, command):
    assert bsc.main([command, str(skill), '--runs-dir', str(skill / 'reports')]) == 1
    assert not (skill / 'reports').exists()


@pytest.mark.parametrize('limit,techniques,expected_calls', [(5, True, 1), (1, True, 0), (5, False, 0)])
def test_live_learning_shares_budget_and_requires_grounded_technique(skill, tmp_path, monkeypatch,
                                                                  limit, techniques, expected_calls):
    import scripts.learn_from_skill as learner
    import scripts.improve_skill as improver
    calls = []
    monkeypatch.setattr(learner, 'learn_from_skill', lambda *a, **k: {
        'status': 'pending_evidence', 'source': {'license': 'MIT'}, 'gap': {'id': 'gap'},
        'hypotheses': [{'technique': 'review evidence'}] if techniques else [],
        'extraction': {'status': 'completed'}, 'call_budget': {'used': 1}})

    def improve(*args, **kwargs):
        calls.append(kwargs)
        return {'status': 'preview', 'call_budget': {'used': 0}}

    monkeypatch.setattr(improver, 'improve_skill', improve)
    reports = tmp_path / 'reports'
    code = bsc.main(['learn', str(skill), '--target', str(skill), '--gap', str(tmp_path / 'gap.json'),
                     '--suite', str(tmp_path / 'suite.json'), '--live', '--max-calls', str(limit),
                     '--runs-dir', str(reports)])
    assert code == (1 if limit == 1 and techniques else 0)
    assert len(calls) == expected_calls
    if calls:
        assert calls[0]['max_calls'] == limit - 1
        assert calls[0]['proposal_context']['hypotheses']
