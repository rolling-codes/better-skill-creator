"""Study reports must replay all paid stages and preserve truthful failures."""
from pathlib import Path

import pytest

from test_improvement_study import (approval, dump, execute, execute_real_candidates,
                                    fake_runtime, manifest, study)


def test_relative_report_path_keeps_candidate_identity(
        manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = execute_real_candidates(manifest, tmp_path, monkeypatch)
    absolute = study.report(output)
    monkeypatch.chdir(tmp_path)
    assert study.report(Path('execution')) == absolute
    assert study.verify(Path('execution'))['status'] == 'passed'


def test_replay_rejects_omitted_paid_candidate_iteration(
        manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = execute_real_candidates(manifest, tmp_path, monkeypatch)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    assert len(row['optimization']['iterations']) == 2
    row['optimization']['iterations'].pop()
    dump(path, row)
    with pytest.raises(ValueError, match='Paid protocol stages'):
        study.report(output)


def test_failed_over_budget_call_keeps_readable_incomplete_receipt(
        manifest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_runtime: None) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)

    def overspend(path: Path, suite_path: Path, *, budget, model: str, receipt_callback, **kwargs) -> dict:
        attempt = budget.consume('baseline:train:train-0:1')
        try:
            budget.record_usage(attempt, {'cost_usd': 3.0})
        except ValueError:
            receipt_callback({'attempt': attempt, 'stage': 'baseline:train:train-0:1',
                              'requested_model': model, 'observed_models': [model],
                              'status': 'incomplete', 'effort': 'medium', 'usage': {'cost_usd': 3.0}})
        return {'status': 'incomplete'}

    monkeypatch.setattr(study, 'improve_skill', overspend)
    output = tmp_path / 'execution'
    result = study.run(prepared, output, live=True, approval_path=approval(prepared))
    assert result['status'] == 'incomplete' and result['over_budget']
    assert result['reported_cost_usd'] == 3.0
    assert result['budget']['used'] == 1
    assert study.report(output) == result
    assert study.verify(output)['status'] == 'incomplete'
    assert (output / 'report.json').is_file()


def test_report_accepts_json_rounded_display_of_exact_receipt_total(
        manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    output = execute(manifest, tmp_path)
    path = output / 'row-0-0/row.json'
    row = study._read(path)
    row['receipts'][0]['usage']['cost_usd'] = 0.1234567890123456
    row['receipts'][1]['usage']['cost_usd'] = 1e-18
    dump(path, row)
    execution_path = output / 'execution.json'
    execution = study._read(execution_path)
    receipts = [receipt for entry in execution['rows']
                for receipt in study._read(output / entry['path'])['receipts']]
    exact = study.sum_usd(receipt['usage']['cost_usd'] for receipt in receipts)
    assert study.decimal_usd(float(exact)) != exact
    execution['budget']['reported_cost_usd'] = float(exact)
    for index in range(2):
        execution['attempt_usage'][index]['reported_usage'] = row['receipts'][index]['usage']
    dump(execution_path, execution)
    result = study.report(output)
    assert result['status'] == 'completed'
    assert result['reported_cost_usd'] == float(exact)


def test_report_accepts_json_rounded_display_of_exact_core_ceiling(
        manifest: Path, tmp_path: Path, fake_runtime: None) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    path = approval(prepared)
    value = study._read(path)
    value.update(approved_usd=1.0, audit_reserved_usd=0.12345678901234566, estimated_cost_usd=0.8)
    dump(path, value)
    exact = study.decimal_usd(value['approved_usd']) - study.decimal_usd(value['audit_reserved_usd'])
    assert study.decimal_usd(float(exact)) != exact
    result = study.run(prepared, tmp_path / 'execution', live=True, approval_path=path)
    assert result['status'] == 'completed' and not result['over_budget']
