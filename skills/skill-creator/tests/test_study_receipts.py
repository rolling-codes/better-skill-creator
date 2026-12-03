"""Study provenance stays opt-in, bounded, and fail-closed on unknown spend."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import claude_process as process
from scripts.call_budget import CallBudget


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict:
    state: dict = {'event': {'result': 'task output', 'modelUsage': {
        'requested-alias': {'canonicalModel': 'claude-sonnet-test'}}, 'total_cost_usd': 0.25}}

    @contextmanager
    def environment():
        yield {}, tmp_path

    def run(command, prompt, **kwargs):
        state['command'] = command
        return state.get('result', process.ProcessResult(stdout=json.dumps(state['event']), returncode=0))

    monkeypatch.setattr(process, 'model_environment', environment)
    monkeypatch.setattr(process, 'claude_command', lambda *args: ['claude', *args])
    monkeypatch.setattr(process, 'run_process', run)
    return state


def test_optional_receipt_preserves_text_and_excludes_raw_event(transport: dict, tmp_path: Path) -> None:
    transport['event']['untrusted'] = 'never publish this source'
    receipts = []
    assert process.call_claude_text('private prompt', cwd=tmp_path, model='sonnet',
                                   receipt_callback=receipts.append) == 'task output'
    assert transport['command'][transport['command'].index('--output-format') + 1] == 'json'
    assert receipts[0] == {'attempt': 1, 'stage': None, 'requested_model': 'sonnet',
                           'observed_models': ['claude-sonnet-test'], 'usage': {'cost_usd': 0.25},
                           'status': 'completed', 'is_error': False, 'error': None}
    assert 'private prompt' not in json.dumps(receipts)
    assert 'never publish' not in json.dumps(receipts)


@pytest.mark.parametrize('models', [None, {}, {'model': {'canonicalModel': '../invalid model'}},
                                   {'model': {'canonicalModel': 'x' * 161}}, {'x' * 170: {}},
                                   {'model': {'canonicalModel': 'ghp_' + 'a' * 36}},
                                   {'ghp_' + 'a' * 36: {}}])
def test_missing_or_invalid_model_identity_is_not_invented(transport: dict, tmp_path: Path, models) -> None:
    transport['event']['modelUsage'] = models
    receipts = []
    process.call_claude_text('task', cwd=tmp_path, receipt_callback=receipts.append)
    assert receipts[0]['observed_models'] == []


def test_receipt_validator_can_reject_response(transport: dict, tmp_path: Path) -> None:
    def reject(receipt: dict) -> None:
        raise ValueError('model mismatch')
    with pytest.raises(ValueError, match='model mismatch'):
        process.call_claude_text('task', cwd=tmp_path, receipt_callback=reject)


@pytest.mark.parametrize('result,error,exception', [
    (process.ProcessResult(timed_out=True), 'timeout', TimeoutError),
    (process.ProcessResult(returncode=1, stderr='secret error'), 'transport_or_exit_failure', RuntimeError),
    (process.ProcessResult(returncode=0, stdout='not json'), 'invalid_result', RuntimeError),
])
def test_failures_emit_safe_incomplete_receipts(transport: dict, tmp_path: Path, result, error, exception) -> None:
    transport['result'] = result
    receipts = []
    with pytest.raises(exception):
        process.call_claude_text('task', cwd=tmp_path, receipt_callback=receipts.append)
    assert receipts[0]['status'] == 'incomplete'
    assert receipts[0]['error'] == error
    assert 'secret error' not in json.dumps(receipts)


def test_shared_dollar_ceiling_is_forwarded_and_reduced(transport: dict, tmp_path: Path) -> None:
    budget = CallBudget(3, max_cost_usd=0.5)
    process.call_claude_text('task', cwd=tmp_path, budget=budget)
    assert transport['command'][-2:] == ['--max-budget-usd', '0.5']
    process.call_claude_text('task', cwd=tmp_path, budget=budget)
    assert transport['command'][-2:] == ['--max-budget-usd', '0.25']
    with pytest.raises(ValueError, match='dollar budget exhausted'):
        process.call_claude_text('task', cwd=tmp_path, budget=budget)
    assert budget.used == 2


def test_unknown_cost_blocks_remaining_dispatches(transport: dict, tmp_path: Path) -> None:
    transport['event'].pop('total_cost_usd')
    budget = CallBudget(3, max_cost_usd=1)
    with pytest.raises(ValueError, match='cost is unavailable'):
        process.call_claude_text('task', cwd=tmp_path, budget=budget)
    with pytest.raises(ValueError, match='cost is unavailable'):
        budget.consume('next')
    assert budget.report()['unknown_cost_attempts'] == 1


def test_pending_attempt_blocks_parallel_cost_oversubscription() -> None:
    budget = CallBudget(3, max_cost_usd=1)
    attempt = budget.consume('first')
    with pytest.raises(ValueError, match='cost is unavailable'):
        budget.consume('parallel')
    budget.record_usage(attempt, {'cost_usd': 0.1})
    assert budget.remaining_cost_usd() == pytest.approx(0.9)


def test_failed_launch_is_charged_and_stops_capped_retries(transport: dict, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args, **kwargs):
        raise OSError('private operating-system diagnostic')
    monkeypatch.setattr(process, 'run_process', fail)
    budget = CallBudget(3, max_cost_usd=1)
    receipts = []
    with pytest.raises(OSError):
        process.call_claude_text('task', cwd=tmp_path, budget=budget, receipt_callback=receipts.append)
    assert budget.used == 1
    assert receipts[0]['error'] == 'launch_failure'
    assert 'private operating' not in json.dumps(receipts)
    with pytest.raises(ValueError, match='cost is unavailable'):
        budget.consume('retry')


@pytest.mark.parametrize('cap', [True, 0, -1, float('nan'), float('inf')])
def test_invalid_dollar_limits_rejected(cap) -> None:
    with pytest.raises(ValueError, match='positive finite'):
        CallBudget(3, max_cost_usd=cap)


def test_over_ceiling_report_is_retained_but_never_accepted(transport: dict, tmp_path: Path) -> None:
    budget = CallBudget(3, max_cost_usd=0.1)
    receipts = []
    with pytest.raises(ValueError, match='dollar budget exhausted'):
        process.call_claude_text('task', cwd=tmp_path, budget=budget, receipt_callback=receipts.append)
    assert receipts[0]['error'] == 'cost_unavailable_or_exhausted'
    assert budget.report()['reported_cost_usd'] == 0.25


def test_decimal_charges_can_exactly_exhaust_the_ceiling() -> None:
    budget = CallBudget(3, max_cost_usd=0.3)
    first = budget.consume('first')
    budget.record_usage(first, {'cost_usd': 0.1})
    second = budget.consume('second')
    budget.record_usage(second, {'cost_usd': 0.2})
    assert budget.report()['reported_cost_usd'] == 0.3
    with pytest.raises(ValueError, match='dollar budget exhausted'):
        budget.consume('next')
    assert budget.used == 2


def test_decimal_currency_still_rejects_actual_overspend() -> None:
    budget = CallBudget(2, max_cost_usd=0.3)
    first = budget.consume('first')
    budget.record_usage(first, {'cost_usd': 0.1})
    second = budget.consume('second')
    with pytest.raises(ValueError, match='dollar budget exhausted'):
        budget.record_usage(second, {'cost_usd': 0.201})
    assert budget.report()['reported_cost_usd'] == 0.301


@pytest.mark.parametrize('result,exception,error', [
    (process.ProcessResult(stdout='{}', timed_out=True), TimeoutError, 'timeout'),
    (process.ProcessResult(stdout='{}', returncode=1), RuntimeError, 'transport_or_exit_failure'),
])
def test_process_failure_precedes_missing_cost_but_keeps_ledger_closed(
        transport: dict, tmp_path: Path, result: process.ProcessResult,
        exception: type[Exception], error: str) -> None:
    transport['result'] = result
    budget = CallBudget(3, max_cost_usd=1)
    receipts = []
    with pytest.raises(exception):
        process.call_claude_text('task', cwd=tmp_path, budget=budget, receipt_callback=receipts.append)
    assert receipts[0]['error'] == error
    assert budget.report()['unknown_cost_attempts'] == 1
    with pytest.raises(ValueError, match='cost is unavailable'):
        budget.consume('next')


def test_uncapped_budget_report_compatibility() -> None:
    budget = CallBudget(3)
    budget.consume()
    assert budget.report() == {'limit': 3, 'used': 1, 'remaining': 2}


def test_explicit_effort_is_dispatched_and_receipted(transport: dict, tmp_path: Path) -> None:
    receipts = []
    process.call_claude_text('task', cwd=tmp_path, effort='medium', receipt_callback=receipts.append)
    assert transport['command'][transport['command'].index('--effort') + 1] == 'medium'
    assert receipts[0]['effort'] == 'medium'


def test_unsupported_effort_fails_before_charging(transport: dict, tmp_path: Path) -> None:
    budget = CallBudget(1)
    with pytest.raises(ValueError, match='effort'):
        process.call_claude_text('task', cwd=tmp_path, effort='highest', budget=budget)
    assert budget.used == 0


def test_exact_decimal_exhaustion_stops_next_dispatch() -> None:
    budget = CallBudget(3, max_cost_usd=0.3)
    budget.record_usage(budget.consume(), {'cost_usd': 0.1})
    budget.record_usage(budget.consume(), {'cost_usd': 0.2})
    assert budget.report()['reported_cost_usd'] == 0.3
    with pytest.raises(ValueError, match='dollar budget exhausted'):
        budget.consume()
    assert budget.used == 2


def test_timeout_with_partial_result_keeps_unknown_cost(transport: dict, tmp_path: Path) -> None:
    transport['result'] = process.ProcessResult(timed_out=True, stdout=json.dumps({'result': 'partial'}))
    budget = CallBudget(3, max_cost_usd=1)
    receipts: list[dict] = []
    with pytest.raises(TimeoutError):
        process.call_claude_text('task', cwd=tmp_path, budget=budget, receipt_callback=receipts.append)
    assert [receipt['error'] for receipt in receipts] == ['timeout']
    assert budget.report()['unknown_cost_attempts'] == 1
    with pytest.raises(ValueError, match='cost is unavailable'):
        budget.consume()
