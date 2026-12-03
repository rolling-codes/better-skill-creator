"""Specification-driven generation selects the requested specialty or fails."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from generators import _main, registry, scaffold_from_spec
from scripts.spec import SkillSpec, _cmd_validate


def complete_spec(name: str, archetype: str) -> SkillSpec:
    """Return a complete intent record for generator dispatch tests."""
    return SkillSpec(name, 'Reviews code against a declared rubric.', ['code'], ['findings'],
                     ['read only'], [], [{'input': 'code', 'output': 'finding'}], ['inspect'],
                     archetype=archetype, outcome='An evidence-backed review.', entailments=['read code'])


def test_known_archetype_spec_validates_and_drives_generation(tmp_path):
    source = tmp_path / 'specsrc'
    source.mkdir()
    complete_spec('code-audit', 'code-review').write(source)
    assert _cmd_validate(source) == 0
    skill = scaffold_from_spec(source, tmp_path / 'output')
    assert skill.name == 'code-audit'
    assert (skill.skill_path / 'references/review-rubric.md').exists()
    assert (skill.skill_path / 'spec.yaml').exists()
    assert 'Bash' not in skill.allowed_tools


def test_unknown_archetype_is_error_without_fallback_or_output(tmp_path, capsys):
    source = tmp_path / 'specsrc'
    source.mkdir()
    complete_spec('code-audit', 'typo-review').write(source)
    assert _cmd_validate(source) == 1
    assert 'not a known generator archetype' in capsys.readouterr().out
    with pytest.raises(ValueError, match='Unknown generator archetype'):
        scaffold_from_spec(source, tmp_path / 'output')
    assert not (tmp_path / 'output').exists()


@pytest.mark.parametrize('contents', ['a scalar', '[invalid yaml', 'name: 12',
                                     'inputs: text', 'archetype: [code-review]'])
def test_malformed_specs_have_friendly_cli_errors(tmp_path, monkeypatch, capsys, contents):
    source = tmp_path / 'spec.yaml'
    source.write_text(contents, encoding='utf-8')
    monkeypatch.setattr(sys, 'argv', ['generators', '--from-spec', str(source), '--output', str(tmp_path / 'out')])
    assert _main() == 1
    assert 'Could not scaffold skill:' in capsys.readouterr().err
    assert not (tmp_path / 'out').exists()


def test_incomplete_or_missing_spec_does_not_generate(tmp_path):
    blank = tmp_path / 'spec.yaml'
    SkillSpec.blank('blank').write(tmp_path)
    with pytest.raises(ValueError, match='Incomplete specification'):
        scaffold_from_spec(blank, tmp_path / 'out')
    with pytest.raises(FileNotFoundError):
        scaffold_from_spec(tmp_path / 'missing.yaml', tmp_path / 'out')
    assert not (tmp_path / 'out').exists()


def test_conflicting_spec_cli_overrides_are_rejected(tmp_path, monkeypatch, capsys):
    source = tmp_path / 'spec.yaml'
    source.write_text('name: example', encoding='utf-8')
    monkeypatch.setattr(sys, 'argv', ['generators', '--from-spec', str(source), '--name', 'override'])
    assert _main() == 1
    assert 'cannot be combined' in capsys.readouterr().err


def test_aliases_select_identical_generator():
    for canonical, aliases in {
        'mcp-integration': ['mcp', 'integration'], 'content-writing': ['content', 'writing', 'authoring'],
        'code-review': ['review', 'audit'], 'workflow-orchestration': ['workflow', 'orchestration', 'pipeline'],
    }.items():
        assert all(registry.for_archetype(alias) is registry.for_archetype(canonical) for alias in aliases)
