"""Audit inputs stay bounded, one-to-one, and recoverable after interrupted writes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from test_improvement_study import audit_files, dump, execute, fake_runtime, manifest, study


def test_audit_ceiling_uses_raw_core_charges_not_rounded_summary(
        manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    execution_path = output / 'execution.json'
    execution = study._read(execution_path)
    charges = iter([0.1, 0.10000000000000002])
    for entry in execution['rows']:
        path = output / entry['path']
        row = study._read(path)
        for receipt in row['receipts']:
            receipt['usage']['cost_usd'] = next(charges, 0.0)
            execution['attempt_usage'][receipt['attempt'] - 1]['reported_usage'] = receipt['usage']
        dump(path, row)
    execution['budget']['reported_cost_usd'] = 0.2
    dump(execution_path, execution)
    assert study.report(output)['status'] == 'completed'
    review, human, transcript = audit_files(output, tmp_path)
    telemetry = study._read(transcript, audit=True)
    telemetry['total_cost_usd'] = 1.8
    dump(transcript, telemetry)
    ledger_path = tmp_path / 'audit-receipts.json'
    ledger = study._read(ledger_path)
    ledger['calls'][0]['cost_usd'] = 1.8
    dump(ledger_path, ledger)
    bind_review(review, transcript, ledger_path, human)
    with pytest.raises(ValueError, match='Combined study and audit exceed'):
        study.import_audit(output, review, human, transcript, ledger_path)


def bind_review(review: Path, transcript: Path, ledger_path: Path, human: Path) -> None:
    """Retain valid provenance when testing content, not transcript mismatches."""
    assessment = study._read(review, audit=True)
    telemetry = study._read(transcript, audit=True)
    telemetry['result'] = json.dumps({key: value for key, value in assessment.items() if key != 'transcript_sha256'})
    dump(transcript, telemetry)
    assessment['transcript_sha256'] = study._hash(transcript.read_bytes())
    dump(review, assessment)
    ledger = study._read(ledger_path)
    ledger['calls'][0]['transcript_sha256'] = assessment['transcript_sha256']
    dump(ledger_path, ledger)
    decision = study._read(human, audit=True)
    decision['review_sha256'] = study._hash(review.read_bytes())
    dump(human, decision)


def test_twenty_valid_large_responses_produce_readable_bounded_export(tmp_path: Path) -> None:
    captures = []
    for condition in ('original', 'candidate'):
        for case_id in ('first', 'second'):
            for trial in range(1, 6):
                name = f'{condition}-{case_id}-{trial}.txt'
                (tmp_path / name).write_bytes(b'x' * (60 * 1024))
                captures.append({'stage': f'confirmation:{condition}:{case_id}:{trial}', 'path': name})
    study._audit_export(tmp_path, {'audit_cases': ['first', 'second']}, captures, {},
                        [{'id': 'first', 'prompt': 'First task'}, {'id': 'second', 'prompt': 'Second task'}])
    path = tmp_path / 'audit-inputs.json'
    assert path.stat().st_size > study.MAX_RESPONSE_BYTES
    assert len(study._read(path, audit=True)['examples']) == 20
    with pytest.raises(ValueError):
        study._read(path)  # Ordinary inputs retain their original 1 MiB limit.


def test_audit_reader_rejects_over_limit_before_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(study, 'MAX_AUDIT_BYTES', 1024)
    path = tmp_path / 'oversized.json'
    with path.open('wb') as stream:
        stream.truncate(1025)
    with pytest.raises(ValueError, match='bounded regular'):
        study._read(path, audit=True)


def test_audit_examples_read_large_export_and_reject_duplicate_sample_stage(manifest: Path, tmp_path: Path,
                                                                           fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    row_root = output / 'row-0-0'
    row = study._read(row_root / 'row.json')
    capture_by_stage = {entry['stage']: entry for entry in row['captures']}
    mapping_path = row_root / 'private-audit-mapping.json'
    audit_path = row_root / 'audit-inputs.json'
    mapping = study._read(mapping_path)
    audit = study._read(audit_path, audit=True)
    labels = {entry['id']: entry for entry in mapping}
    for example in audit['examples']:
        text = 'OK ' + 'x' * (120 * 1024)
        example['text'] = text
        capture = capture_by_stage[labels[example['id']]['stage']]
        (row_root / capture['path']).write_text(text, encoding='utf-8')
    dump(audit_path, audit)
    assert audit_path.stat().st_size > study.MAX_RESPONSE_BYTES
    assert len(study._audit_examples(output)[0]) == 60
    duplicate = dict(mapping[0], id='extra-duplicate-trial')
    mapping.append(duplicate)
    copied = next(item for item in audit['examples'] if item['id'] == mapping[0]['id'])
    audit['examples'].append(dict(copied, id=duplicate['id']))
    dump(mapping_path, mapping)
    dump(audit_path, audit)
    with pytest.raises(ValueError, match='exactly once'):
        study._audit_examples(output)


@pytest.mark.parametrize('invalid', [None, 'not-an-object', 4])
def test_non_object_findings_are_validation_errors(invalid: object) -> None:
    with pytest.raises(ValueError, match='findings must be objects'):
        study._audit_verdicts([invalid], {'sample': {'text': 'OK'}})


@pytest.mark.parametrize('invalid', [None, 'not-an-object', 4])
def test_non_object_criteria_are_validation_errors(invalid: object) -> None:
    criteria: list[Any] = [{'criterion': number, 'verdict': 'pass', 'evidence': 'OK'} for number in range(1, 5)]
    criteria[0] = invalid
    with pytest.raises(ValueError, match='all four criteria'):
        study._audit_verdicts([{'id': 'sample', 'criteria': criteria}], {'sample': {'text': 'OK'}})


@pytest.mark.parametrize('with_human', [False, True])
def test_identical_audit_retry_finishes_report_after_write_failure(manifest: Path, tmp_path: Path,
                                                                 fake_runtime: None, monkeypatch: pytest.MonkeyPatch,
                                                                 with_human: bool) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    target = 'audited-report.json' if with_human else 'independent-audited-report.json'
    original_write = study._write
    failed = False

    def fail_report_once(path: Path, value: object) -> None:
        nonlocal failed
        if path.name == target and not failed:
            failed = True
            raise OSError('Simulated report storage failure')
        original_write(path, value)

    monkeypatch.setattr(study, '_write', fail_report_once)
    with pytest.raises(OSError, match='storage failure'):
        study.import_audit(output, review, human if with_human else None, transcript, tmp_path / 'audit-receipts.json')
    accepted = (output / 'audit-import/independent-review.json').read_bytes()
    assert not (output / target).exists()
    result = study.import_audit(output, review, human if with_human else None, transcript, tmp_path / 'audit-receipts.json')
    assert result['independent_audit_complete']
    assert (output / 'audit-import/independent-review.json').read_bytes() == accepted
    assert study.verify(output)['status'] == 'passed'
    changed = study._read(review)
    changed['reviewer']['model'] = 'claude-replaced-identity'
    dump(review, changed)
    with pytest.raises(ValueError, match='cannot be replaced'):
        study.import_audit(output, review, human if with_human else None, transcript, tmp_path / 'audit-receipts.json')


@pytest.mark.parametrize('mutation,error', [('missing_id', 'every frozen example'),
                                           ('wrong_quote', 'actual measured response'),
                                           ('changed_audit', 'frozen inputs')])
def test_content_rejection_uses_valid_transcript_bindings(manifest: Path, tmp_path: Path, fake_runtime: None,
                                                         mutation: str, error: str) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    value = study._read(review)
    if mutation == 'missing_id':
        value['findings'].pop()
    elif mutation == 'wrong_quote':
        value['findings'][0]['criteria'][0]['evidence'] = 'This text was never produced.'
    else:
        value['audit_inputs']['row-0-0/audit-inputs.json'] = '0' * 64
    dump(review, value)
    bind_review(review, transcript, tmp_path / 'audit-receipts.json', human)
    with pytest.raises(ValueError, match=error):
        study.import_audit(output, review, human, transcript, tmp_path / 'audit-receipts.json')


def test_transcript_mismatch_has_its_own_regression(manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    value = study._read(review)
    value['reviewer']['model'] = 'claude-unrecorded-model'
    dump(review, value)
    with pytest.raises(ValueError, match='original Claude transcript'):
        study.import_audit(output, review, human, transcript, tmp_path / 'audit-receipts.json')
