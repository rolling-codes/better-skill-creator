"""Retain useful concurrent-review regressions in the chosen study protocol."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_improvement_study import (approval, audit_files, dump, execute, execute_real_candidates,
                                    fake_runtime, manifest, study)


def test_confirmed_candidate_cannot_be_relabelled_as_an_optimization_rejection(
        manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = execute_real_candidates(manifest, tmp_path, monkeypatch)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    assert row['optimization']['decision'] == 'keep'
    row['optimization'].update(decision='revert', candidate_path=None)
    row.update(confirmation_candidate=None, decision='no_candidate')
    dump(path, row)
    with pytest.raises(ValueError, match='final decision'):
        study.report(output)


def test_unplanned_paid_stage_rejected_with_otherwise_consistent_cost_and_attempts(
        manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    rogue = 'candidate:3:train:train-0:1'
    row['captures'].append(dict(row['captures'][0], stage=rogue))
    row['receipts'].append(dict(row['receipts'][0], stage=rogue))
    dump(path, row)
    execution_path = output / 'execution.json'
    execution = study._read(execution_path)
    receipts = []
    for entry in execution['rows']:
        row_path = output / entry['path']
        current = study._read(row_path)
        for receipt in current['receipts']:
            receipt['attempt'] = len(receipts) + 1
            receipts.append(receipt)
        dump(row_path, current)
    execution['attempt_usage'] = [{'stage': receipt['stage'], 'reported_usage': receipt['usage']}
                                  for receipt in receipts]
    execution['budget'].update(used=len(receipts), remaining=study.CORE_CALLS - len(receipts),
                               reported_cost_usd=float(study.sum_usd(
                                   receipt['usage']['cost_usd'] for receipt in receipts)))
    dump(execution_path, execution)
    with pytest.raises(ValueError, match='Paid protocol stages'):
        study.report(output)


def test_actual_transport_overage_remains_readable_and_prevents_a_second_launch(
        manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import claude_process as process

    monkeypatch.setattr(study, 'claude_command', lambda *args: ['mock-claude', *args])
    monkeypatch.setattr(study.subprocess, 'check_output', lambda *args, **kwargs: '2.1.318')
    monkeypatch.setattr(process, 'claude_command', lambda *args: ['mock-claude', *args])
    launches: list[list[str]] = []

    def transport(command: list[str], prompt: str, **kwargs) -> process.ProcessResult:
        launches.append(command)
        return process.ProcessResult(returncode=0, stdout=json.dumps({
            'is_error': False, 'result': 'OK',
            'modelUsage': {'claude-model-20261201-a': {}}, 'total_cost_usd': 2.01}))

    monkeypatch.setattr(process, 'run_process', transport)
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    output = tmp_path / 'execution'
    result = study.run(prepared, output, live=True, approval_path=approval(prepared))
    assert result['status'] == 'incomplete' and result['over_budget']
    assert result['budget']['reported_cost_usd'] == 2.01
    assert len(launches) == 1
    assert study._read(output / 'report.json') == study.report(output) == result
    assert study.verify(output)['status'] == 'incomplete'


def test_human_upgrade_retry_keeps_accepted_decisions_after_report_write_failure(
        manifest: Path, tmp_path: Path, fake_runtime: None, monkeypatch: pytest.MonkeyPatch) -> None:
    output = execute(manifest, tmp_path)
    review, human, transcript = audit_files(output, tmp_path)
    receipts = tmp_path / 'audit-receipts.json'
    study.import_audit(output, review, None, transcript, receipts)
    original_write = study._write
    failed = False

    def fail_once(path: Path, value: object) -> None:
        nonlocal failed
        if path.name == 'audited-report.json' and not failed:
            failed = True
            raise OSError('Injected human report publication failure')
        original_write(path, value)

    monkeypatch.setattr(study, '_write', fail_once)
    with pytest.raises(OSError, match='publication failure'):
        study.import_audit(output, review, human, transcript, receipts)
    accepted_path = output / 'audit-import/human-adjudication.json'
    accepted = accepted_path.read_bytes()
    assert not (output / 'audited-report.json').exists()
    changed = study._read(human, audit=True)
    changed['by'] = 'Different human'
    changed_path = tmp_path / 'changed-human.json'
    dump(changed_path, changed)
    with pytest.raises(ValueError, match='cannot be replaced'):
        study.import_audit(output, review, changed_path, transcript, receipts)
    result = study.import_audit(output, review, human, transcript, receipts)
    assert result['human_adjudication_complete']
    assert accepted_path.read_bytes() == accepted
    assert study.verify(output)['status'] == 'passed'
