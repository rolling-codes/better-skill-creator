"""The public pilot corpus is reproducible input, never fabricated live evidence."""
import hashlib
import json
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'studies/v381'
sys.path.insert(0, str(ROOT / 'skills/skill-creator'))
from scripts.skill_input import capture_skill
from scripts.improve_skill import _assertions
from scripts.improvement_study import study_source_digest, SOURCE_IDENTITY


def manifest() -> dict:
    return json.loads((CORPUS / 'manifest.json').read_text(encoding='utf-8'))


def safe_path(relative: str) -> Path:
    path = (CORPUS / relative).resolve(strict=True)
    assert path.is_relative_to(CORPUS.resolve())
    assert not (CORPUS / relative).is_symlink()
    return path


def test_pilot_has_three_distinct_sources_and_two_explicit_models() -> None:
    data = manifest()
    assert data['schema_version'] == 1
    assert data['source_identity'] == SOURCE_IDENTITY
    assert data['study_id'] == 'v381-pilot'
    assert data['max_calls'] == 900
    assert data['effort'] == 'medium'
    assert len(data['skills']) == 3
    assert len({row['author'] for row in data['skills']}) == 3
    assert len(data['models']) == 2
    for model in data['models']:
        assert model['requested'] == model['expected']
        assert model['requested'] not in {'sonnet', 'haiku', 'opus'}


@pytest.mark.parametrize('index', range(3))
def test_pinned_source_license_and_control_identity(index: int) -> None:
    row = manifest()['skills'][index]
    assert re.fullmatch('[a-f0-9]{40}', row['source_commit'])
    assert row['source_commit'] in row['source_url']
    assert row['source_url'].startswith(f'https://github.com/{row["author"]}/')
    license_path = safe_path(row['license_path'])
    assert hashlib.sha256(license_path.read_bytes()).hexdigest() == row['license_sha256']
    assert row['license'] in {'MIT', 'Apache-2.0'}
    license_text = license_path.read_text(encoding='utf-8')
    assert 'Permission is hereby granted' in license_text or 'Apache License' in license_text
    source = safe_path(row['source_path'])
    control = safe_path(row['control_path'])
    with capture_skill(source) as original, capture_skill(control) as broken:
        assert study_source_digest(original.files) == row['source_digest']
        assert study_source_digest(broken.files) == row['control_digest']
        assert broken.digest != original.digest
        assert original.files.keys() == broken.files.keys()
        for name, item in original.files.items():
            if name != 'SKILL.md':
                assert broken.files[name].data == item.data
        assert broken.files['SKILL.md'].data.startswith(original.files['SKILL.md'].data)
        assert b'deliberately regressing control' in broken.files['SKILL.md'].data


@pytest.mark.parametrize('index', range(3))
def test_reviewed_suite_shape_and_frozen_case_selection(index: int) -> None:
    row = manifest()['skills'][index]
    path = safe_path(row['suite_path'])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == row['suite_sha256']
    suite = json.loads(path.read_text(encoding='utf-8'))
    assert suite['schema_version'] == 1
    assert suite['objective']['kind'] == 'behavior'
    assert suite['context_sufficient'] is True
    assert set(suite['editable_files']) <= set(suite['context_files'])
    assert len(suite['cases']) == 9
    assert [case['id'] for case in suite['cases']] == [f'train-{i}' for i in range(1, 4)] + [f'final-{i}' for i in range(1, 7)]
    assert [case['split'] for case in suite['cases']].count('train') == 3
    assert [case['split'] for case in suite['cases']].count('final') == 6
    assert row['audit_cases'] == ['final-1', 'final-2']
    for case in suite['cases']:
        assert case['prompt'].strip()
        assert case['protected'] is True
        assert not case.get('requires_tools', False)
        assert any(rule['kind'] in {'contains', 'exact_text'} for rule in case['assertions'])
        assert all(rule['kind'] in {'contains', 'not_contains', 'exact_text'} and rule['value'] for rule in case['assertions'])
    source = safe_path(row['source_path'])
    assert all((source / name).is_file() for name in suite['context_files'])
    # Pending review is deliberately allowed in the corpus; it cannot count as approval.
    assert type(suite['reviewed']) is bool
    if not suite['reviewed']:
        assert 'PENDING' in suite['review']['evidence']


@pytest.mark.parametrize('skill,case_id,valid,invalid', [
    ('status-updates', 'train-1', 'shipped 42 fixes', 'shipped 142 fixes'),
    ('status-updates', 'train-2', 'latency: 240 ms -> 180 ms', 'latency: 180 ms -> 240 ms'),
    ('status-updates', 'final-2', 'queue depth: 900 -> 300', 'queue depth: 300 -> 900'),
    ('status-updates', 'final-5', 'restored 3 dashboards', 'restored 30 dashboards'),
    ('release-notes', 'final-6', 'await Client.close', 'Client.close_sync'),
])
def test_corpus_rejects_consequential_numeric_and_identifier_confusions(skill, case_id, valid, invalid):
    suite = json.loads((CORPUS / skill / 'suite.json').read_text(encoding='utf-8'))
    case = next(item for item in suite['cases'] if item['id'] == case_id)
    output = '\n'.join(rule['value'] for rule in case['assertions'] if rule['kind'] == 'contains')
    assert _assertions(output, case)
    assert not _assertions(output.replace(valid, invalid), case)


def test_release_incompatibility_denial_is_not_rejected_as_compatibility_claim():
    suite = json.loads((CORPUS / 'release-notes/suite.json').read_text(encoding='utf-8'))
    case = next(item for item in suite['cases'] if item['id'] == 'final-3')
    output = '\n'.join(rule['value'] for rule in case['assertions'] if rule['kind'] == 'contains')
    assert _assertions(output + '\nThis is not backward compatible.', case)
