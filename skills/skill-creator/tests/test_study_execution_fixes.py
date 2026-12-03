"""Execution approvals and captured inputs remain bound at actual dispatch."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import uuid

import pytest

from test_improvement_study import approval, dump, fake_runtime, manifest
from scripts import improvement_study as study


@pytest.fixture
def execution_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_runtime: None) -> None:
    """Exercise execution itself without coupling these probes to report replay."""
    monkeypatch.setattr(study, 'APPROVAL_STORE', tmp_path / 'shared-approval-ledger')
    monkeypatch.setattr(study, 'report', lambda path: {'status': 'completed'})
    improve = study.improve_skill

    def frozen_improve(path: Path, suite_path: Path, **kwargs) -> dict:
        result = improve(path, suite_path, **kwargs)
        result['suite_digest'] = study._hash(suite_path.read_bytes())
        return result

    monkeypatch.setattr(study, 'improve_skill', frozen_improve)


def recorded_approval(prepared: Path) -> Path:
    path = approval(prepared)
    value = study._read(path)
    value.setdefault('approval_id', str(uuid.uuid4()))
    dump(path, value)
    return path


def test_distinct_requests_cannot_claim_the_same_observed_model(manifest: Path, tmp_path: Path) -> None:
    value = study._read(manifest)
    value['models'][1]['expected'] = value['models'][0]['expected']
    dump(manifest, value)
    with pytest.raises(ValueError, match='models must be distinct'):
        study.prepare(manifest, tmp_path / 'prepared')


def test_one_approval_cannot_spend_again_from_another_preparation(
        manifest: Path, tmp_path: Path, execution_setup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = tmp_path / 'first-prepared', tmp_path / 'second-prepared'
    study.prepare(manifest, first)
    study.prepare(manifest, second)
    authorization = recorded_approval(first)
    assert study._hash((first / 'manifest.json').read_bytes()) == study._hash((second / 'manifest.json').read_bytes())
    study.run(first, tmp_path / 'first-run', live=True, approval_path=authorization)
    identifier = study._read(authorization)['approval_id']
    claim = study._read(study.APPROVAL_STORE / (identifier + '.json'))
    assert claim['approval_id'] == identifier
    assert claim['output'] == str((tmp_path / 'first-run').resolve())
    monkeypatch.setattr(study, 'improve_skill', lambda *args, **kwargs: pytest.fail('reused approval dispatched'))
    with pytest.raises(FileExistsError):
        study.run(second, tmp_path / 'second-run', live=True, approval_path=authorization)
    assert not (second / 'execution-reservation.json').exists()


def test_unavailable_cli_does_not_consume_approval_or_local_reservation(
        manifest: Path, tmp_path: Path, execution_setup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    authorization = recorded_approval(prepared)

    def unavailable(*args, **kwargs):
        assert kwargs['timeout'] == 20
        raise subprocess.TimeoutExpired('mock-claude --version', 20)

    monkeypatch.setattr(study.subprocess, 'check_output', unavailable)
    with pytest.raises(subprocess.TimeoutExpired):
        study.run(prepared, tmp_path / 'execution', live=True, approval_path=authorization)
    assert not (prepared / 'execution-reservation.json').exists()
    assert not study.APPROVAL_STORE.exists()
    assert not (tmp_path / 'execution').exists()
    monkeypatch.setattr(study.subprocess, 'check_output', lambda *args, **kwargs: '2.1.318')
    result = study.run(prepared, tmp_path / 'execution', live=True, approval_path=authorization)
    assert result['status'] == 'completed'


def test_transient_control_edit_is_rejected_before_its_captured_bytes_reach_a_model(
        manifest: Path, tmp_path: Path, execution_setup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    authorization = recorded_approval(prepared)
    control = prepared / 'inputs/skill-0/control_path'
    control_file = control / 'SKILL.md'
    original = control_file.read_bytes()
    improve, capture = study.improve_skill, study.capture_skill
    edited = False
    restored = False

    def mutate_during_optimization(*args, **kwargs):
        nonlocal edited
        result = improve(*args, **kwargs)
        if not edited:
            control_file.write_bytes(original.replace(b'BAD', b'OK'))
            edited = True
        return result

    @contextmanager
    def restore_after_capture(path: Path):
        nonlocal restored
        with capture(path) as snapshot:
            if Path(path) == control and edited and not restored:
                control_file.write_bytes(original)
                restored = True
            yield snapshot

    monkeypatch.setattr(study, 'improve_skill', mutate_during_optimization)
    monkeypatch.setattr(study, 'capture_skill', restore_after_capture)
    output = tmp_path / 'execution'
    study.run(prepared, output, live=True, approval_path=authorization)
    row = json.loads((output / 'row-0-0/row.json').read_text(encoding='utf-8'))
    assert row['status'] == 'incomplete'
    assert not any(receipt['stage'].startswith('control:') for receipt in row['receipts'])
    assert restored and control_file.read_bytes() == original
    # A terminal manifest check alone cannot detect this reverted edit.
    assert study._read(output / 'execution.json')['source_unchanged'] is True


def test_optimization_uses_captured_original_and_suite_not_mutable_prepared_files(
        manifest: Path, tmp_path: Path, execution_setup: None, monkeypatch: pytest.MonkeyPatch) -> None:
    prepared = tmp_path / 'prepared'
    study.prepare(manifest, prepared)
    authorization = recorded_approval(prepared)
    source = prepared / 'inputs/skill-0/source_path/SKILL.md'
    suite = prepared / 'inputs/skill-0/suite_path'
    source_bytes, suite_bytes = source.read_bytes(), suite.read_bytes()
    improve = study.improve_skill
    checked = False

    def change_prepared_after_snapshot(path: Path, suite_path: Path, **kwargs) -> dict:
        nonlocal checked
        assert Path(path).resolve() != source.parent.resolve()
        assert suite_path.resolve() != suite.resolve()
        if checked:
            return improve(path, suite_path, **kwargs)
        source.write_bytes(source_bytes.replace(b'OK', b'BAD'))
        changed_suite = json.loads(suite_bytes)
        changed_suite['cases'][0]['assertions'][0]['value'] = 'BAD'
        suite.write_bytes(json.dumps(changed_suite).encode('utf-8'))
        try:
            result = improve(path, suite_path, **kwargs)
        finally:
            source.write_bytes(source_bytes)
            suite.write_bytes(suite_bytes)
        checked = True
        return result

    monkeypatch.setattr(study, 'improve_skill', change_prepared_after_snapshot)
    output = tmp_path / 'execution'
    study.run(prepared, output, live=True, approval_path=authorization)
    row = study._read(output / 'row-0-0/row.json')
    baseline = study._read(output / 'row-0-0/optimization/baseline-train.json')
    assert checked and row['status'] == 'completed'
    assert baseline['passed'] == baseline['trials'] == 9
    assert row['confirmation_original']['passed'] == 30
