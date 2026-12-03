"""Replayable study evidence must reflect frozen inputs and actual responses."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import improvement_study as study


def dump(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


@pytest.fixture
def manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(study, 'APPROVAL_STORE', tmp_path / 'approval-ledger')
    monkeypatch.setattr(study, '_identity', lambda: {'commit': 'a' * 40, 'tree': 'b' * 40, 'clean': True})
    base = tmp_path / 'sources'
    base.mkdir()
    skills = []
    for index in range(3):
        name = f'skill-{index}'
        for condition, body in [('original', 'OK'), ('control', 'BAD')]:
            folder = base / name / condition
            folder.mkdir(parents=True)
            (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Text task\n---\n{body}', encoding='utf-8')
        suite = {'schema_version': 1, 'reviewed': True,
                 'review': {'by': 'human', 'evidence': 'fixture review'}, 'context_sufficient': True,
                 'objective': {'kind': 'behavior', 'name': 'Precise text requirement'},
                 'context_files': ['SKILL.md'], 'editable_files': ['SKILL.md'],
                 'cases': [{'id': f'{split}-{number}', 'split': split, 'prompt': 'Return the required output.',
                            'assertions': [{'kind': 'exact_text', 'value': 'OK'}]}
                           for split, count in [('train', 3), ('final', 6)] for number in range(count)]}
        dump(base / name / 'suite.json', suite)
        (base / name / 'LICENSE').write_text('MIT license fixture', encoding='utf-8')
        with study.capture_skill(base / name / 'original') as captured:
            source_digest = study.study_source_digest(captured.files)
        with study.capture_skill(base / name / 'control') as captured:
            control_digest = study.study_source_digest(captured.files)
        skills.append({'id': name, 'author': f'org-{index}', 'source_url': f'https://example.org/{name}',
                       'source_commit': str(index) * 40, 'license': 'MIT', 'license_path': f'{name}/LICENSE',
                       'license_sha256': study._hash((base / name / 'LICENSE').read_bytes()),
                       'source_path': f'{name}/original', 'source_digest': source_digest,
                       'control_path': f'{name}/control', 'control_digest': control_digest,
                       'suite_path': f'{name}/suite.json', 'suite_sha256': study._hash((base / name / 'suite.json').read_bytes()),
                       'audit_cases': ['final-0', 'final-1']})
    path = base / 'manifest.json'
    dump(path, {'schema_version': 1, 'study_id': 'fixture', 'source_identity': study.SOURCE_IDENTITY,
                'max_calls': 900, 'skills': skills,
                'effort': 'medium', 'reviewed': True, 'review': {'by': 'human', 'evidence': 'fixture review'},
                'models': [{'requested': 'claude-model-20261201-a', 'expected': 'claude-model-20261201-a'},
                           {'requested': 'claude-model-20261201-b', 'expected': 'claude-model-20261201-b'}]})
    return path


@pytest.fixture
def fake_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(study, 'claude_command', lambda *args: ['mock-claude', *args])
    monkeypatch.setattr(study.subprocess, 'check_output', lambda *args, **kwargs: '2.1.318')

    def evaluate(files: dict, cases: list[dict], *, budget: study.CallBudget, stage: str,
                 receipt_callback, response_callback, model: str, trials: int = 3, **kwargs) -> dict:
        text = 'BAD' if files['SKILL.md'].data.endswith(b'BAD') else 'OK'
        rows = []
        for case in cases:
            outcomes = []
            for number in range(trials):
                label = f'{stage}:{case["id"]}:{number + 1}'
                attempt = budget.consume(label)
                budget.record_usage(attempt, {'cost_usd': 0.001})
                receipt_callback({'attempt': attempt, 'stage': label, 'requested_model': model,
                                  'observed_models': [model], 'status': 'completed', 'effort': 'medium',
                                  'usage': {'cost_usd': 0.001}})
                response_callback(label, text)
                outcomes.append({'passed': study._assertions(text, case), 'response_sha256': study._hash(text.encode())})
            rows.append({'id': case['id'], 'passed': sum(item['passed'] for item in outcomes), 'trials': trials, 'outcomes': outcomes})
        return {'cases': rows, 'trials': trials * len(cases), 'passed': sum(row['passed'] for row in rows)}

    def improve(path: Path, suite_path: Path, *, output: Path, budget, model, receipt_callback, response_callback, **kwargs) -> dict:
        output.mkdir()
        suite, suite_digest = study.load_suite(suite_path)
        with study.capture_skill(path) as captured:
            digest = captured.digest
            result = evaluate(captured.files, [case for case in suite['cases'] if case['split'] == 'train'],
                              budget=budget, stage='baseline:train', model=model,
                              receipt_callback=receipt_callback, response_callback=response_callback)
        dump(output / 'baseline-train.json', result)
        hypothesis = 'Preserve the unchanged drafting guidance without a training gain.'
        proposal = json.dumps({'hypothesis': hypothesis, 'edits': [
            {'path': 'SKILL.md', 'content': captured.files['SKILL.md'].data.decode('utf-8')}]})
        attempt = budget.consume('proposal:1')
        budget.record_usage(attempt, {'cost_usd': 0.001})
        receipt_callback({'attempt': attempt, 'stage': 'proposal:1', 'requested_model': model,
                          'observed_models': [model], 'status': 'completed', 'effort': 'medium',
                          'usage': {'cost_usd': 0.001}})
        response_callback('proposal:1', proposal)
        candidate_root = output / 'iteration-1/candidate'
        study.copy_snapshot(captured.files, candidate_root)
        candidate = evaluate(captured.files, [case for case in suite['cases'] if case['split'] == 'train'],
                             budget=budget, stage='candidate:1:train', model=model,
                             receipt_callback=receipt_callback, response_callback=response_callback)
        return {'status': 'completed', 'source_digest': digest, 'suite_digest': suite_digest,
                'decision': 'no_improvement', 'iterations': [
                    {'iteration': 1, 'hypothesis': hypothesis, 'decision': 'revert',
                     'reason': 'no_protected_training_gain', 'candidate_digest': digest,
                     'baseline': result, 'candidate': candidate}], 'candidate_path': None}

    monkeypatch.setattr(study, '_evaluate', evaluate)
    monkeypatch.setattr(study, 'improve_skill', improve)


def execute(manifest: Path, tmp_path: Path) -> Path:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    output = tmp_path / 'execution'
    result = study.run(prepared, output, live=True, approval_path=approval(prepared))
    assert result['status'] == 'completed'
    return output


def approval(prepared: Path) -> Path:
    path = prepared.parent / 'approval.json'
    dump(path, {'approved': True, 'approval_id': str(uuid.uuid4()),
                'manifest_sha256': study._hash((prepared / 'manifest.json').read_bytes()),
                'approved_usd': 2.0, 'audit_reserved_usd': 0.25, 'estimated_cost_usd': 1.5,
                'estimated_max_calls': 900, 'approved_by': 'fixture user', 'evidence': 'fixture authorization',
                'approved_at': '2026-12-03', 'pricing_source': 'fixture pricing'})
    return path


def test_complete_pilot_reports_no_gain_honestly_and_rejects_controls(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    report = study.report(output)
    assert len(report['rows']) == 6
    assert all(row['decision'] == 'no_candidate' and row['control_rejected'] for row in report['rows'])
    assert not report['semantic_usefulness_verified']
    assert not report['independent_audit_complete']
    assert not report['human_adjudication_complete']
    assert study.verify(output)['status'] == 'passed'


def test_replay_rejects_changed_response_even_when_result_was_successful(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    capture = next((output / 'row-0-0/captures').iterdir())
    capture.write_text('changed', encoding='utf-8')
    with pytest.raises(ValueError, match='response'):
        study.verify(output)


def test_replay_rejects_forged_aggregate_score(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    row['confirmation_original']['passed'] = 0
    dump(path, row)
    with pytest.raises(ValueError, match='totals'):
        study.verify(output)


def test_replay_rejects_missing_scheduled_combination(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'execution.json'
    value = study._read(path)
    value['rows'].pop()
    dump(path, value)
    with pytest.raises(ValueError, match='scheduled'):
        study.verify(output)


def test_changed_suite_is_rejected_before_dispatch(manifest: Path, tmp_path: Path) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    (prepared / 'inputs/skill-0/suite_path').write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError, match='suite bytes changed'):
        study.run(prepared, tmp_path / 'execution', live=True, approval_path=approval(prepared))


@pytest.mark.parametrize('mutation', ['empty_prompt', 'alias', 'same_author', 'unknown_license'])
def test_invalid_study_inputs_cannot_prepare(manifest: Path, tmp_path: Path, mutation: str) -> None:
    value = study._read(manifest)
    if mutation == 'empty_prompt':
        path = manifest.parent / value['skills'][0]['suite_path']
        suite = study._read(path)
        suite['cases'][0]['prompt'] = ' '
        dump(path, suite)
        value['skills'][0]['suite_sha256'] = study._hash(path.read_bytes())
    elif mutation == 'alias':
        value['models'][0]['requested'] = 'sonnet'
    elif mutation == 'same_author':
        value['skills'][1]['author'] = value['skills'][0]['author']
    else:
        value['skills'][0]['license'] = 'unknown'
    dump(manifest, value)
    with pytest.raises(ValueError):
        study.prepare(manifest, tmp_path / 'prepared')


def test_run_requires_explicit_live_and_spending_approval(manifest: Path, tmp_path: Path) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    with pytest.raises(ValueError, match='approved dollar'):
        study.run(prepared, tmp_path / 'execution')
    assert not (tmp_path / 'execution').exists()


def test_identity_mismatch_preserves_all_incomplete_rows(manifest: Path, tmp_path: Path, fake_runtime: None,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    real_receipt = study._receipt

    def wrong_model(model: dict, receipts: list[dict], event: dict) -> None:
        event = dict(event, observed_models=['different-model-20261201'])
        real_receipt(model, receipts, event)

    monkeypatch.setattr(study, '_receipt', wrong_model)
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    output = tmp_path / 'execution'
    result = study.run(prepared, output, live=True, approval_path=approval(prepared))
    assert result['status'] == 'incomplete'
    assert len(result['rows']) == 6
    assert all(row['status'] == 'incomplete' for row in result['rows'])


def test_case_regression_cannot_be_hidden_by_total_gain() -> None:
    original = {'passed': 3, 'cases': [{'id': 'a', 'passed': 3}, {'id': 'b', 'passed': 0}]}
    candidate = {'passed': 5, 'cases': [{'id': 'a', 'passed': 2}, {'id': 'b', 'passed': 3}]}
    assert study._decision(original, candidate) == 'rejected'


def test_zero_success_control_is_rejected_without_claiming_a_measured_decline() -> None:
    baseline = {'passed': 0, 'cases': [{'id': 'a', 'passed': 0}]}
    control = {'passed': 0, 'cases': [{'id': 'a', 'passed': 0}]}
    assert study._no_regression(control, baseline)
    assert study._decision(baseline, control) == 'rejected'


def test_capture_refuses_credential_shaped_public_output(tmp_path: Path) -> None:
    # Construct an inert recognizable provider-shaped token without storing a live credential.
    token = 'ghp_' + 'aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5'
    with pytest.raises(ValueError, match='safely captured'):
        study._capture(tmp_path, 'test', token, [])
    assert not (tmp_path / 'captures').exists()


def test_replay_rejects_forged_spending_totals(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'execution.json'
    value = study._read(path)
    value['budget']['reported_cost_usd'] = 0
    dump(path, value)
    with pytest.raises(ValueError, match='budget'):
        study.verify(output)


def test_replay_rejects_duplicate_charged_attempts(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    row['receipts'][1]['attempt'] = row['receipts'][0]['attempt']
    dump(path, row)
    with pytest.raises(ValueError, match='attempts'):
        study.verify(output)


def test_replay_cannot_promote_an_unselected_candidate(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    row['confirmation_candidate'] = row['confirmation_original']
    dump(path, row)
    with pytest.raises(ValueError, match='selection'):
        study.verify(output)


def test_unreviewed_manifest_prepares_as_pending_and_cannot_run(manifest: Path, tmp_path: Path) -> None:
    value = study._read(manifest)
    value['reviewed'] = False
    dump(manifest, value)
    prepared = tmp_path / 'prepared'
    assert study.prepare(manifest, prepared)['status'] == 'pending_review'
    with pytest.raises(ValueError, match='independent recorded review'):
        study.run(prepared, tmp_path / 'execution', live=True, approval_path=approval(prepared))


def execute_real_candidates(manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from scripts import improve_skill as engine

    monkeypatch.setattr(study, 'claude_command', lambda *args: ['mock-claude', *args])
    monkeypatch.setattr(study.subprocess, 'check_output', lambda *args, **kwargs: '2.1.318')

    def transport(prompt: str, *, budget, stage: str, model: str, receipt_callback, effort: str, **kwargs) -> str:
        attempt = budget.consume(stage)
        budget.record_usage(attempt, {'cost_usd': 0.001})
        receipt_callback({'attempt': attempt, 'stage': stage, 'requested_model': model, 'observed_models': [model],
                          'status': 'completed', 'effort': effort, 'usage': {'cost_usd': 0.001}})
        if stage.startswith('proposal:'):
            return json.dumps({'hypothesis': 'Clarify the requested output.',
                               'edits': [{'path': 'SKILL.md', 'content':
                                          '---\nname: study-sample\ndescription: Return precise text when asked for the fixture task.\n---\n'
                                          '# Text task\n\n## Workflow\nReturn OK for the requested text task.\n'}]})
        if stage.startswith('control:'):
            return 'BAD'
        if stage.startswith(('baseline:', 'confirmation:original:')) and ':final-0:' in stage or stage.startswith('baseline:train:train-0:'):
            return 'BAD'
        return 'OK'

    monkeypatch.setattr(engine, 'call_claude_text', transport)
    output = execute(manifest, tmp_path)
    result = study.report(output)
    assert all(row['decision'] == 'confirmed_gain' for row in result['rows'])
    assert all(row['candidate']['passed'] == 30 for row in result['rows'])
    assert study.verify(output)['status'] == 'passed'
    row = study._read(output / 'row-0-0/row.json')
    assert Path(row['optimization']['candidate_path']).is_dir()
    assert row['optimization']['decision'] == 'keep'
    return output


def test_real_improvement_engine_selects_and_confirms_candidate(manifest: Path, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    output = execute_real_candidates(manifest, tmp_path, monkeypatch)
    row = study._read(output / 'row-0-0/row.json')
    candidate = Path(row['optimization']['candidate_path'])
    (candidate / 'SKILL.md').write_text((candidate / 'SKILL.md').read_text(encoding='utf-8') + '\nUnmeasured change.\n', encoding='utf-8')
    with study.capture_skill(candidate) as captured:
        row['optimization']['candidate_digest'] = captured.digest
    dump(output / 'row-0-0/row.json', row)
    with pytest.raises(ValueError, match='captured proposal edits'):
        study.verify(output)


def audit_files(output: Path, tmp_path: Path) -> tuple[Path, Path, Path]:
    examples, _, hashes = study._audit_examples(output)
    findings = [{'id': key, 'criteria': [{'criterion': number, 'verdict': 'pass', 'evidence': example['text']}
                                        for number in range(1, 5)],
                 'assertion_shortcoming': {'kind': 'none', 'rationale': 'The exact text requirement is sufficient for this fixture.'}}
                for key, example in examples.items()]
    review = {'schema_version': 1, 'reviewer': {'kind': 'claude', 'model': 'claude-fixture-1'},
              'blinded': True, 'condition_labels_seen': False, 'audit_inputs': hashes, 'findings': findings}
    transcript = tmp_path / 'transcript.json'
    dump(transcript, {'is_error': False, 'modelUsage': {'claude-fixture-1': {}},
                      'total_cost_usd': 0.01, 'result': json.dumps(review)})
    review['transcript_sha256'] = study._hash(transcript.read_bytes())
    review_path = tmp_path / 'review.json'
    dump(review_path, review)
    human_path = tmp_path / 'human.json'
    dump(human_path, {'schema_version': 1, 'kind': 'human', 'by': 'fixture human',
                      'review_sha256': study._hash(review_path.read_bytes()), 'findings': findings})
    dump(tmp_path / 'audit-receipts.json', {'calls': [{'requested_model': 'claude-fixture-1',
         'observed_models': ['claude-fixture-1'], 'effort': 'medium', 'cost_usd': 0.01,
         'transcript_sha256': review['transcript_sha256']}]})
    return review_path, human_path, transcript


def test_empty_task_output_can_be_audited_as_failure_but_never_positive_evidence() -> None:
    examples = {'empty-output': {'text': ''}}
    findings = [{'id': 'empty-output', 'criteria': [
        {'criterion': index, 'verdict': 'fail', 'evidence': ''} for index in range(1, 5)]}]
    assert len(study._audit_verdicts(findings, examples)['empty-output']) == 4
    findings[0]['criteria'][0]['verdict'] = 'pass'
    with pytest.raises(ValueError, match='quote the actual measured response'):
        study._audit_verdicts(findings, examples)


def test_study_input_identity_ignores_host_write_bits_but_binds_bytes_and_execution() -> None:
    from scripts.file_policy import SourceFile

    windows = {'SKILL.md': SourceFile(b'original', 0o666)}
    linux = {'SKILL.md': SourceFile(b'original', 0o644)}
    assert study.study_source_digest(windows) == study.study_source_digest(linux)
    assert study.source_digest(windows) != study.source_digest(linux)
    assert study.study_source_digest(linux) != study.study_source_digest({'SKILL.md': SourceFile(b'changed', 0o644)})
    assert study.study_source_digest(linux) != study.study_source_digest({'SKILL.md': SourceFile(b'original', 0o755)})


def test_human_can_resolve_preserved_independent_uncertainty(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    assessment = study._read(review)
    key = assessment['findings'][0]['id']
    assessment['findings'][0]['criteria'][0]['verdict'] = 'undetermined'
    telemetry = study._read(transcript)
    telemetry['result'] = json.dumps({name: value for name, value in assessment.items() if name != 'transcript_sha256'})
    dump(transcript, telemetry)
    assessment['transcript_sha256'] = study._hash(transcript.read_bytes())
    dump(review, assessment)
    receipt_path = tmp_path / 'audit-receipts.json'
    ledger = study._read(receipt_path)
    ledger['calls'][0]['transcript_sha256'] = assessment['transcript_sha256']
    dump(receipt_path, ledger)
    adjudication = study._read(human)
    adjudication['review_sha256'] = study._hash(review.read_bytes())
    adjudication['findings'][0]['rationale'] = 'The human resolved the preserved uncertainty from the supplied task facts.'
    dump(human, adjudication)
    result = study.import_audit(output, review, human, transcript, receipt_path)
    assert result['independent_audit_complete'] and result['human_adjudication_complete']
    assert key in result['audit']['independent_uncertain_examples']
    assert key in result['audit']['preserved_disagreements']


def test_audit_keeps_original_review_and_separate_human_adjudication(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    result = study.import_audit(output, review, None, transcript, tmp_path / 'audit-receipts.json')
    assert result['audit']['independent_audit_complete']
    assert not result['semantic_usefulness_verified']
    result = study.import_audit(output, None, human, None)
    assert result['audit']['status'] == 'completed'
    assert not result['semantic_usefulness_verified']  # No generated candidate exists.
    assert (output / 'audit-import/independent-review.json').read_bytes() == review.read_bytes()
    assert study.verify(output)['status'] == 'passed'


def test_unresolved_human_verdict_cannot_verify_semantic_usefulness(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    value = study._read(human)
    value['findings'][0]['criteria'][0]['verdict'] = 'undetermined'
    value['findings'][0]['rationale'] = 'Evidence is insufficient to adjudicate the independent assessment.'
    dump(human, value)
    result = study.import_audit(output, review, human, transcript, tmp_path / 'audit-receipts.json')
    assert result['audit']['status'] == 'undetermined'
    assert result['audit']['preserved_disagreements']
    assert not result['semantic_usefulness_verified']


def test_numeric_cap_without_manifest_bound_approval_cannot_dispatch(manifest: Path, tmp_path: Path) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    with pytest.raises(ValueError, match='recorded approved'):
        study.run(prepared, tmp_path / 'execution', live=True, approved_usd=2.0)
    path = approval(prepared)
    value = study._read(path)
    value['manifest_sha256'] = '0' * 64
    dump(path, value)
    with pytest.raises(ValueError, match='Approval must bind'):
        study.run(prepared, tmp_path / 'execution', live=True, approval_path=path)


def test_audit_cost_receipt_must_match_original_provider_telemetry(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    ledger_path = tmp_path / 'audit-receipts.json'
    ledger = study._read(ledger_path)
    ledger['calls'][0]['cost_usd'] = 0.0
    dump(ledger_path, ledger)
    with pytest.raises(ValueError, match='telemetry'):
        study.import_audit(output, review, human, transcript, ledger_path)


def test_approval_reserves_one_execution_even_with_fresh_output(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    execute(manifest, tmp_path)
    with pytest.raises(FileExistsError):
        study.run(tmp_path / 'prepared', tmp_path / 'second-execution', live=True,
                  approval_path=tmp_path / 'approval.json')


def test_bad_audit_extraction_does_not_poison_completed_study(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    original = review.read_bytes()
    review.write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError):
        study.import_audit(output, review, human, transcript, tmp_path / 'audit-receipts.json')
    assert not (output / 'audit-import').exists()
    review.write_bytes(original)
    result = study.import_audit(output, review, human, transcript, tmp_path / 'audit-receipts.json')
    assert result['audit']['status'] == 'completed'
