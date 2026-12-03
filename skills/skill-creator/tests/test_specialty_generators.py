"""Specialty templates expose distinct contracts without silently granting powers."""
from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from generators import registry
from scripts.lint import lint
from scripts.quick_validate import validate_skill
from scripts.semantic_analysis import semantic_analyze
from scripts.skill_ir import Skill
from scripts.static_analysis import analyze
from scripts.tests_loader import load_trigger_suite

SPECIALTIES = {
    'mcp-integration': ('integration-contract.md', 'partial failure'),
    'content-writing': ('output-template.md', 'factual'),
    'code-review': ('review-rubric.md', 'reproduction'),
    'workflow-orchestration': ('phases.md', 'exit condition'),
}


@pytest.mark.parametrize('archetype', SPECIALTIES)
def test_specialty_contract_is_linked_read_only_and_not_prematurely_measured(tmp_path, archetype):
    reference, concept = SPECIALTIES[archetype]
    skill = registry.for_archetype(archetype).scaffold(
        'sample', 'TODO: author a specific description.', tmp_path)
    assert set(skill.allowed_tools) == {'Read', 'Grep', 'Glob'}
    assert 'INCOMPLETE' in skill.body
    assert f'references/{reference}' in skill.dependencies
    contract = (skill.skill_path / 'references' / reference).read_text(encoding='utf-8')
    assert concept in (contract + skill.body).lower()
    assert load_trigger_suite(skill.skill_path / 'tests') == []
    proposals = yaml.safe_load((skill.skill_path / 'tests/candidates/acceptance.yaml').read_text(encoding='utf-8'))
    assert len(proposals) >= 3 and all(case['reviewed'] is False for case in proposals)
    assert not validate_skill(skill.skill_path)[0]
    assert any(f.rule == 'placeholder-description' and f.severity == 'error' for f in lint(skill))


@pytest.mark.parametrize('archetype', SPECIALTIES)
def test_authored_specialty_can_pass_offline_structure_and_reference_gates(tmp_path, archetype):
    skill = registry.for_archetype(archetype).scaffold(
        'sample', 'Reviews provided examples against a declared task contract. Use for sample reviews, not publishing.', tmp_path)
    for file in [skill.skill_path / 'SKILL.md', *(skill.skill_path / 'references').glob('*.md')]:
        text = re.sub(r'<!--.*?-->', 'The reviewed example contract defines this requirement.',
                      file.read_text(encoding='utf-8'), flags=re.DOTALL)
        text = text.replace('INCOMPLETE: author the placeholders, review the proposed tests, and validate before use.',
                            'The example requirements and routing cases were reviewed for this test.')
        file.write_text(text, encoding='utf-8')
    (skill.skill_path / 'tests/should_trigger.yaml').write_text(
        '- prompt: Review the supplied sample.\n  expected: true\n', encoding='utf-8')
    (skill.skill_path / 'tests/should_not_trigger.yaml').write_text(
        '- prompt: Publish a new article.\n  expected: false\n', encoding='utf-8')
    authored = Skill.from_path(skill.skill_path)
    valid, message = validate_skill(skill.skill_path)
    assert valid, message
    findings = lint(authored) + analyze(authored) + semantic_analyze(authored)
    assert not [f for f in findings if f.severity == 'error']


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'a/b', 'a\\b', 'CON', 'con', 'bad name', 'a' * 65])
@pytest.mark.parametrize('archetype', ['default', 'mcp-integration'])
def test_unsafe_names_cannot_create_or_escape_directories(tmp_path, name, archetype):
    with pytest.raises(ValueError):
        registry.for_archetype(archetype).scaffold(name, 'A useful description.', tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('archetype', ['default', *SPECIALTIES])
def test_existing_destination_is_preserved(tmp_path, archetype):
    destination = tmp_path / 'sample'
    destination.mkdir()
    marker = destination / 'SKILL.md'
    marker.write_text('existing source', encoding='utf-8')
    with pytest.raises(FileExistsError):
        registry.for_archetype(archetype).scaffold('sample', 'A useful description.', tmp_path)
    assert marker.read_text(encoding='utf-8') == 'existing source'
