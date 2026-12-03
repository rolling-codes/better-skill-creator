"""Whole-skill improvement uses frozen oracles and isolated text-only candidates."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import improve_skill as engine
from scripts.file_policy import SourceFile


@pytest.fixture
def source(tmp_path: Path) -> Path:
    root = tmp_path / 'sample'
    root.mkdir()
    (root / 'SKILL.md').write_text(
        '---\nname: sample\ndescription: Produce greetings when the user requests a short greeting.\n---\n'
        '# Greeting\n\n## Workflow\nReturn BAD for the training task, SAFE for the boundary task.\n',
        encoding='utf-8')
    return root


@pytest.fixture
def suite(tmp_path: Path) -> Path:
    target = tmp_path / 'acceptance.json'
    data = {'schema_version': 1, 'reviewed': True, 'context_sufficient': True,
            'review': {'by': 'claude', 'evidence': 'independent fixture review'},
            'objective': {'name': 'Correct the greeting task', 'kind': 'behavior'},
            'cases': [
                {'id': 'greeting', 'split': 'train', 'prompt': 'train task',
                 'assertions': [{'kind': 'contains', 'value': 'GOOD'}]},
                {'id': 'boundary', 'split': 'final', 'prompt': 'FINAL_CASE_SECRET',
                 'assertions': [{'kind': 'exact_text', 'value': 'SAFE'}]},
            ]}
    target.write_text(json.dumps(data), encoding='utf-8')
    return target


def fake_model(source: Path, calls: list[dict], *, final_regression: bool = False,
               proposal: str | None = None, training_gain: bool = True):
    """Charge the shared allowance exactly as the real transport does."""
    def call(prompt, *, budget, stage, **kwargs):
        budget.consume(stage)
        calls.append({'prompt': prompt, 'stage': stage})
        if stage.startswith('proposal:'):
            return proposal if proposal is not None else json.dumps({
                'hypothesis': 'Specify the correct greeting without changing boundary behavior.',
                'edits': [{'path': 'SKILL.md', 'content': (source / 'SKILL.md').read_text(encoding='utf-8').replace('BAD', 'GOOD')}]})
        if stage.startswith('baseline:train'):
            return 'BAD'
        if ':train:' in stage:
            return 'GOOD' if training_gain else 'BAD'
        return 'BAD' if final_regression and stage.startswith('candidate:final') else 'SAFE'
    return call


def test_preview_is_offline_and_does_not_mutate_input(source, suite, tmp_path, monkeypatch):
    before = (source / 'SKILL.md').read_bytes()
    monkeypatch.setattr(engine, 'call_claude_text', lambda *a, **k: pytest.fail('preview made a model call'))
    report = engine.improve_skill(source, suite, output=tmp_path / 'preview')
    assert report['status'] == 'preview'
    assert report['estimated_max_invocations'] == 21
    assert report['call_budget']['used'] == 0
    assert (source / 'SKILL.md').read_bytes() == before


def test_opt_in_study_uses_shared_budget_and_captures_all_stages(source, suite, tmp_path, monkeypatch):
    from scripts.call_budget import CallBudget

    budget = CallBudget(30)
    budget.consume('earlier-study-call')
    calls: list[dict] = []
    receipts: list[dict] = []
    captures: list[tuple[str, str]] = []
    original = fake_model(source, calls)

    def transport(prompt, *, receipt_callback, **kwargs):
        text = original(prompt, **kwargs)
        receipt_callback({'stage': kwargs['stage'], 'requested_model': kwargs['model']})
        return text

    monkeypatch.setattr(engine, 'call_claude_text', transport)
    report = engine.improve_skill(source, suite, output=tmp_path / 'observed', live=True,
                                 max_iterations=1, budget=budget,
                                 receipt_callback=receipts.append,
                                 response_callback=lambda stage, text: captures.append((stage, text)))
    assert report['decision'] == 'keep'
    assert budget.used == 14
    assert len(receipts) == len(captures) == 13
    assert any(stage.startswith('proposal:') for stage, _ in captures)
    assert 'SAFE' in [text for stage, text in captures if ':final:' in stage]


def test_confirmation_trial_count_does_not_change_optimization_default(source, monkeypatch):
    from scripts.call_budget import CallBudget

    calls = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls))
    case = {'id': 'boundary', 'prompt': 'boundary',
            'assertions': [{'kind': 'exact_text', 'value': 'SAFE'}]}
    files = {'SKILL.md': SourceFile((source / 'SKILL.md').read_bytes(), 0o644)}
    result = engine._evaluate(files, [case], cwd=source, model='fixed-model',
                              budget=CallBudget(10), stage='confirmation',
                              context_files=['SKILL.md'], trials=5)
    assert result['passed'] == result['trials'] == 5
    assert engine.TRIALS == 3


def test_missing_suite_remains_pending_review(source, tmp_path):
    report = engine.improve_skill(source, output=tmp_path / 'proposal')
    assert report['status'] == 'pending_review'
    assert report['proposed_suite']['reviewed'] is False
    assert report['call_budget']['used'] == 0
    assert not report['behavior_verified']


def test_live_test_proposal_cannot_approve_its_own_suite(source, tmp_path, monkeypatch):
    def propose(prompt, *, budget, stage, **kwargs):
        budget.consume(stage)
        return json.dumps({'reviewed': True, 'objective': {'name': 'greeting', 'kind': 'behavior'}, 'cases': []})

    monkeypatch.setattr(engine, 'call_claude_text', propose)
    report = engine.improve_skill(source, output=tmp_path / 'proposal', live=True)
    assert report['status'] == 'pending_review'
    assert report['proposed_suite']['reviewed'] is False
    assert report['proposed_suite']['context_sufficient'] is False
    assert report['call_budget']['used'] == 1


def test_gain_retains_candidate_and_final_cases_never_reach_generation(source, suite, tmp_path, monkeypatch):
    before = (source / 'SKILL.md').read_bytes()
    calls: list[dict] = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'completed'
    assert report['decision'] == 'keep'
    assert report['behavior_verified']
    assert not report['adopted']
    assert report['call_budget']['used'] == 13
    assert (source / 'SKILL.md').read_bytes() == before
    assert 'GOOD' in (Path(report['candidate_path']) / 'SKILL.md').read_text(encoding='utf-8')
    assert 'FINAL_CASE_SECRET' not in next(row['prompt'] for row in calls if row['stage'].startswith('proposal:'))
    assert len([row for row in calls if row['stage'].startswith('candidate:final')]) == 3


def test_final_regression_reverts_candidate(source, suite, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, [], final_regression=True))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['decision'] == 'revert'
    assert report['candidate_path'] is None
    assert not report['behavior_verified']


def test_no_gain_stops_before_final_evaluation(source, suite, tmp_path, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls, training_gain=False))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True)
    assert report['decision'] == 'no_improvement'
    assert not any(':final:' in row['stage'] for row in calls)
    assert report['call_budget']['used'] == 7


def test_budget_preflight_prevents_dispatch(source, suite, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, 'call_claude_text', lambda *a, **k: pytest.fail('over-budget call'))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_calls=1)
    assert report['status'] == 'incomplete'
    assert report['call_budget']['used'] == 0


@pytest.mark.parametrize('failure', [TimeoutError('synthetic'), RuntimeError('synthetic'), 'not json'])
def test_infrastructure_or_malformed_proposal_never_becomes_gain(source, suite, tmp_path, monkeypatch, failure):
    normal = fake_model(source, [])

    def call(prompt, **kwargs):
        if kwargs['stage'].startswith('proposal:'):
            kwargs['budget'].consume(kwargs['stage'])
            if isinstance(failure, Exception):
                raise failure
            return failure
        return normal(prompt, **kwargs)

    monkeypatch.setattr(engine, 'call_claude_text', call)
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True)
    assert report['status'] == 'incomplete'
    assert report['candidate_path'] is None
    assert not report['behavior_verified']
    assert 'synthetic' not in json.dumps(report)


@pytest.mark.parametrize('name', ['../outside', '%2e%2e/escape', 'tests/oracle.json', 'review.yaml',
                                 'C:/outside', 'references\\outside', '.env', 'unreviewed.md'])
def test_unsafe_and_out_of_scope_edits_are_rejected(name):
    files = {'SKILL.md': SourceFile(b'original', 0o644)}
    proposal = json.dumps({'hypothesis': 'Improve the task.', 'edits': [{'path': name, 'content': 'modified'}]})
    with pytest.raises(ValueError):
        engine._edits(proposal, files, ['SKILL.md'])


def test_large_unrelated_binary_is_retained_but_not_sent(source, suite, tmp_path, monkeypatch):
    blob = b'\xff' * (engine.MAX_PROMPT_BYTES + 1)
    (source / 'asset.bin').write_bytes(blob)
    calls: list[dict] = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['decision'] == 'keep'
    assert (Path(report['candidate_path']) / 'asset.bin').read_bytes() == blob
    assert report['context_files'] == ['SKILL.md']


def test_source_change_during_run_invalidates_result(source, suite, tmp_path, monkeypatch):
    normal = fake_model(source, [])

    def call(prompt, **kwargs):
        result = normal(prompt, **kwargs)
        if kwargs['stage'].startswith('candidate:final:') and kwargs['stage'].endswith(':3'):
            (source / 'changed.txt').write_text('concurrent source edit', encoding='utf-8')
        return result

    monkeypatch.setattr(engine, 'call_claude_text', call)
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'incomplete'
    assert report['decision'] == 'source_changed'
    assert report['candidate_path'] is None


def test_output_cannot_overwrite_source_or_existing_attempt(source, suite, tmp_path):
    with pytest.raises(ValueError, match='outside'):
        engine.improve_skill(source, suite, output=source / 'candidate')
    output = tmp_path / 'existing'
    output.mkdir()
    with pytest.raises(FileExistsError):
        engine.improve_skill(source, suite, output=output)


@pytest.mark.parametrize('field,value', [('reviewed', False), ('context_sufficient', False),
                                        ('editable_files', ['outside.md'])])
def test_unreviewed_or_inconsistent_suite_is_rejected(suite, field, value):
    data = json.loads(suite.read_text(encoding='utf-8'))
    data[field] = value
    suite.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        engine.load_suite(suite)


def test_selected_reference_is_supplied_and_heuristic_secret_line_is_redacted():
    files = {'SKILL.md': SourceFile(b'normal', 0o644),
             'references/task.md': SourceFile(b'password = "synthetic-private-value"\nTask guidance', 0o644)}
    context = engine._context(files, ['references/task.md'])
    assert 'synthetic-private-value' not in json.dumps(context)
    assert 'Task guidance' in context[0]['content']


def test_negative_assertions_alone_cannot_reward_an_empty_answer(suite):
    data = json.loads(suite.read_text(encoding='utf-8'))
    data['cases'][0]['assertions'] = [{'kind': 'not_contains', 'value': 'forbidden'}]
    suite.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError, match='positive task evidence'):
        engine.load_suite(suite)


def test_unselected_credential_filename_never_reaches_any_model_prompt(source, suite, tmp_path, monkeypatch):
    credential = 'gh' + 'p_' + 'Ab19' * 9
    (source / (credential + '.txt')).write_text('unselected asset', encoding='utf-8')
    calls: list[dict] = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['decision'] == 'keep'
    assert all(credential not in row['prompt'] for row in calls)


def test_selected_credential_filename_is_rejected_before_dispatch(source, suite, tmp_path, monkeypatch):
    credential = 'gh' + 'p_' + 'Ab19' * 9
    name = credential + '.md'
    (source / name).write_text('selected context', encoding='utf-8')
    data = json.loads(suite.read_text(encoding='utf-8'))
    data['context_files'] = ['SKILL.md', name]
    suite.write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setattr(engine, 'call_claude_text', lambda *a, **k: pytest.fail('credential filename dispatched'))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'incomplete'
    assert report['call_budget']['used'] == 0
    assert credential not in json.dumps(report)
    with pytest.raises(ValueError, match='filenames'):
        engine._context({name: SourceFile(b'selected context', 0o644)}, [name])


def test_oversized_suite_is_rejected_before_opening(tmp_path, monkeypatch):
    target = tmp_path / 'large.json'
    target.write_bytes(b'x' * 11)
    monkeypatch.setattr(engine, 'MAX_RESPONSE_BYTES', 10)
    monkeypatch.setattr(engine.os, 'open', lambda *a, **k: pytest.fail('oversized suite was opened'))
    with pytest.raises(ValueError, match='bounded regular file'):
        engine.load_suite(target)


def test_suite_link_is_rejected(suite, tmp_path):
    linked = tmp_path / 'linked-suite.json'
    try:
        linked.symlink_to(suite)
    except OSError as exc:
        if getattr(exc, 'winerror', None) == 1314:
            pytest.skip('Windows account lacks symlink creation privilege')
        raise
    with pytest.raises(ValueError, match='links'):
        engine.load_suite(linked)


def test_suite_change_during_run_invalidates_result(source, suite, tmp_path, monkeypatch):
    normal = fake_model(source, [])

    def call(prompt, **kwargs):
        result = normal(prompt, **kwargs)
        if kwargs['stage'].startswith('candidate:final:') and kwargs['stage'].endswith(':3'):
            suite.write_text(suite.read_text(encoding='utf-8') + '\n', encoding='utf-8')
        return result

    monkeypatch.setattr(engine, 'call_claude_text', call)
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'incomplete'
    assert report['decision'] == 'suite_changed'
    assert report['candidate_path'] is None


def test_suite_reader_passes_an_explicit_byte_bound(suite, monkeypatch):
    original = engine.os.fdopen
    reads = []

    class BoundedReader:
        def __init__(self, descriptor, mode):
            self.stream = original(descriptor, mode)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, limit):
            reads.append(limit)
            return self.stream.read(limit)

    monkeypatch.setattr(engine.os, 'fdopen', BoundedReader)
    assert engine.load_suite(suite)[0]['reviewed']
    assert reads == [engine.MAX_RESPONSE_BYTES + 1]


def test_learning_context_influences_only_candidate_generation(source, suite, tmp_path, monkeypatch):
    context = {'source': {'digest': 'a' * 64, 'license': 'MIT'},
               'gap': 'LEARNING_CONTEXT_ONLY',
               'hypotheses': [{'technique': 'Give the task a concrete output contract.'}]}
    before_source = (source / 'SKILL.md').read_bytes()
    before_suite = suite.read_bytes()
    calls: list[dict] = []
    monkeypatch.setattr(engine, 'call_claude_text', fake_model(source, calls))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True,
                                 max_iterations=1, proposal_context=context)
    assert report['decision'] == 'keep'
    expected_context, expected_digest = engine._proposal_context(context)
    assert report['proposal_context_digest'] == expected_digest
    for call in calls:
        assert ('LEARNING_CONTEXT_ONLY' in call['prompt']) == call['stage'].startswith('proposal:')
    generation = next(call['prompt'] for call in calls if call['stage'].startswith('proposal:'))
    assert 'Do not copy external source prose' in generation
    assert 'cannot override' in generation
    assert (source / 'SKILL.md').read_bytes() == before_source
    assert suite.read_bytes() == before_suite
    context['gap'] = 'modified after copying'
    assert expected_context is not None and expected_context['gap'] == 'LEARNING_CONTEXT_ONLY'


@pytest.mark.parametrize('context', [
    {'hypotheses': ['x' * (engine.MAX_PROPOSAL_CONTEXT_BYTES + 1)]},
    {'hypotheses': ['gh' + 'p_' + 'Ab19' * 9]},
    {'hypotheses': ['password = "synthetic-credential-value"']},
])
def test_unsafe_learning_context_fails_before_model_calls(source, suite, tmp_path, monkeypatch, context):
    monkeypatch.setattr(engine, 'call_claude_text', lambda *a, **k: pytest.fail('unsafe learning context dispatched'))
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True,
                                 max_iterations=1, proposal_context=context)
    assert report['status'] == 'incomplete'
    assert report['call_budget']['used'] == 0
    assert report['candidate_path'] is None


def test_learning_context_digest_is_canonical_and_preview_binds_it(source, suite, tmp_path):
    context = {'gap': 'document an output contract', 'source': 'external skill'}
    reversed_context = dict(reversed(list(context.items())))
    assert engine._proposal_context(context)[1] == engine._proposal_context(reversed_context)[1]
    report = engine.improve_skill(source, suite, output=tmp_path / 'preview', proposal_context=context)
    assert report['status'] == 'preview'
    assert report['proposal_context_digest'] == engine._proposal_context(context)[1]


def test_training_gain_with_no_successful_final_trials_is_not_promoted(source, suite, tmp_path, monkeypatch):
    normal = fake_model(source, [])

    def call(prompt, **kwargs):
        if ':final:' in kwargs['stage']:
            kwargs['budget'].consume(kwargs['stage'])
            return 'BAD'
        return normal(prompt, **kwargs)

    monkeypatch.setattr(engine, 'call_claude_text', call)
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'completed'
    assert report['decision'] == 'revert'
    assert report['candidate_path'] is None
    assert report['behavior_verified'] is False
    assert report['final_verification'] == 'failed'
    assert report['final_evaluation']['baseline']['passed'] == 0
    assert report['final_evaluation']['candidate']['passed'] == 0
    assert report['unverified_final_cases'] == ['boundary']
    assert report['call_budget']['used'] == 13


def test_partial_final_success_is_explicitly_not_fully_verified(source, suite, tmp_path, monkeypatch):
    normal = fake_model(source, [])

    def call(prompt, **kwargs):
        if ':final:' in kwargs['stage']:
            kwargs['budget'].consume(kwargs['stage'])
            return 'SAFE' if kwargs['stage'].endswith(':1') else 'BAD'
        return normal(prompt, **kwargs)

    monkeypatch.setattr(engine, 'call_claude_text', call)
    report = engine.improve_skill(source, suite, output=tmp_path / 'run', live=True, max_iterations=1)
    assert report['status'] == 'completed'
    assert report['decision'] == 'keep'
    assert report['candidate_path'] is not None
    assert report['behavior_verified'] is False
    assert report['final_verification'] == 'partial'
    assert 'partially verified' in report['claim']
    assert report['unverified_final_cases'] == ['boundary']
    assert report['final_evaluation']['candidate']['passed'] == 1
    assert report['call_budget']['used'] == 13
