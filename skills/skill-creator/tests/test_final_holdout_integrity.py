"""Optimizer scores must describe exactly the clean executions it requested."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import run_loop as RL
from scripts.run_eval import _aggregate_results
from scripts.structured_logging import QueryOutcome


def _result(cases: list[dict], runs: int = 2, passed: bool = True) -> dict:
    rows = [dict(case, **{"pass": passed, "runs": runs, "ok_runs": runs,
                         "failed_runs": 0, "status": "passed" if passed else "failed",
                         "triggers": runs if case["should_trigger"] == passed else 0,
                         "trigger_rate": 1.0 if case["should_trigger"] == passed else 0.0})
            for case in cases]
    return {"results": rows, "summary": {"total": len(rows),
            "passed": len(rows) if passed else 0, "failed": 0 if passed else len(rows),
            "errored": 0, "infrastructure_failed": False,
            "status": "passed" if passed else "failed"}}


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, evaluate, threshold: float = 0.5) -> dict:
    cases = [{"query": f"q{i}", "should_trigger": bool(i % 2)} for i in range(12)]
    monkeypatch.setattr(RL, "run_eval", evaluate)
    monkeypatch.setattr(RL, "parse_skill_md", lambda path: ("demo", "description", "body"))
    monkeypatch.setattr(RL, "improve_description", lambda **kwargs: pytest.fail("must not optimize invalid results"))
    return RL.run_loop(cases, tmp_path, None, 1, 5, 1, 2, threshold, 0.2, "test", False,
                       val_holdout=0.2, max_calls=100)


@pytest.mark.parametrize("passed", [True, False])
def test_valid_final_partition_accepts_reordering_and_clean_task_failures(monkeypatch, tmp_path, passed):
    calls: list[list[dict]] = []

    def evaluate(eval_set, **kwargs):
        calls.append(eval_set)
        result = _result(eval_set, passed=passed if len(calls) == 2 else True)
        result["results"].reverse()
        return result

    output = _run(monkeypatch, tmp_path, evaluate)
    assert len(calls) == 2
    total = len(calls[-1])
    assert output["held_out_score"] == f"{total if passed else 0}/{total}"
    assert not output["exit_reason"].startswith("infrastructure_failed")


@pytest.mark.parametrize("phase", ["loop", "held-out"])
@pytest.mark.parametrize("corruption", [
    "unrelated", "label", "nonboolean-label", "duplicate", "missing", "extra",
    "nonobject-row", "missing-pass", "nonboolean-pass", "missing-runs", "short-runs",
    "missing-ok-runs", "missing-failed-runs", "short-ok-runs", "boolean-runs", "failed-run", "execution-error",
    "errors", "incomplete-status", "summary-total", "summary-passed", "summary-failed",
    "summary-errored", "summary-status", "missing-summary", "missing-results",
    "nonobject", "infrastructure-failed",
    "contradictory-status", "contradictory-pass", "missing-status", "missing-triggers",
    "missing-rate", "boolean-triggers", "negative-triggers", "excess-triggers", "float-triggers",
    "boolean-rate", "negative-rate", "excess-rate", "nan-rate", "infinite-rate", "inconsistent-rate",
])
def test_malformed_partition_stops_without_a_score(monkeypatch, tmp_path, phase, corruption):
    calls = 0

    def evaluate(eval_set, **kwargs):
        nonlocal calls
        calls += 1
        result = _result(eval_set)
        if calls != (1 if phase == "loop" else 2):
            return result
        row = result["results"][0]
        if corruption == "unrelated":
            row["query"] = "not-requested"
        elif corruption == "label":
            row["should_trigger"] = not row["should_trigger"]
        elif corruption == "nonboolean-label":
            row["should_trigger"] = int(row["should_trigger"])
        elif corruption == "duplicate":
            result["results"][1] = dict(row)
        elif corruption == "missing":
            result["results"].pop()
        elif corruption == "extra":
            result["results"].append(dict(row))
        elif corruption == "nonobject-row":
            result["results"][0] = None
        elif corruption == "missing-pass":
            row.pop("pass")
        elif corruption == "nonboolean-pass":
            row["pass"] = "true"
        elif corruption == "missing-runs":
            row.pop("runs")
        elif corruption == "short-runs":
            row["runs"] = 1
        elif corruption == "missing-ok-runs":
            row.pop("ok_runs")
        elif corruption == "missing-failed-runs":
            row.pop("failed_runs")
        elif corruption == "short-ok-runs":
            row["ok_runs"] = 1
        elif corruption == "boolean-runs":
            row["runs"] = True
        elif corruption == "failed-run":
            row["failed_runs"] = 1
        elif corruption == "execution-error":
            row["execution_error"] = "timeout"
        elif corruption == "errors":
            row["errors"] = ["timeout"]
        elif corruption == "incomplete-status":
            row["status"] = "incomplete"
        elif corruption in ("summary-total", "summary-passed", "summary-failed", "summary-errored"):
            result["summary"][corruption[8:]] += 1
        elif corruption == "summary-status":
            result["summary"]["status"] = "incomplete"
        elif corruption == "missing-summary":
            result.pop("summary")
        elif corruption == "missing-results":
            result.pop("results")
        elif corruption == "nonobject":
            return None
        elif corruption == "infrastructure-failed":
            result["summary"]["infrastructure_failed"] = True
        elif corruption == "contradictory-status":
            row["status"] = "failed"
        elif corruption == "contradictory-pass":
            row["triggers"] = 0 if row["should_trigger"] else 2
            row["trigger_rate"] = row["triggers"] / 2
        elif corruption == "missing-status":
            row.pop("status")
        elif corruption == "missing-triggers":
            row.pop("triggers")
        elif corruption == "missing-rate":
            row.pop("trigger_rate")
        elif corruption in ("boolean-triggers", "negative-triggers", "excess-triggers", "float-triggers"):
            row["triggers"] = {"boolean-triggers": True, "negative-triggers": -1,
                               "excess-triggers": 3, "float-triggers": 1.0}[corruption]
        elif corruption in ("boolean-rate", "negative-rate", "excess-rate", "nan-rate", "infinite-rate", "inconsistent-rate"):
            row["trigger_rate"] = {"boolean-rate": True, "negative-rate": -0.1,
                                   "excess-rate": 1.1, "nan-rate": float("nan"),
                                   "infinite-rate": float("inf"), "inconsistent-rate": 0.5}[corruption]
        else:
            pytest.fail(f"Unhandled corruption: {corruption}")
        return result

    output = _run(monkeypatch, tmp_path, evaluate)
    assert calls == (1 if phase == "loop" else 2)
    assert output["exit_reason"].startswith("infrastructure_failed")
    assert output["infrastructure_error_detail"]
    assert output["held_out_score"] is None
    assert output["iterations_run"] == (0 if phase == "loop" else 1)
    if phase == "loop":
        assert output["best_score"] is None
        assert output["best_train_score"] is None


@pytest.mark.parametrize("threshold", [0.0, 1 / 3, 0.5, 1.0])
@pytest.mark.parametrize("triggers", [0, 1, 2, 3])
def test_verdict_validation_accepts_actual_aggregator_boundaries(threshold: float, triggers: int) -> None:
    cases = [{"query": "positive", "should_trigger": True}, {"query": "negative", "should_trigger": False}]
    observations = [QueryOutcome.triggered_ok() for _ in range(triggers)]
    observations += [QueryOutcome.not_triggered_ok() for _ in range(3 - triggers)]
    rows, summary = _aggregate_results(
        {case["query"]: observations for case in cases},
        {case["query"]: case for case in cases}, threshold,
    )
    assert RL._validated_results({"results": rows, "summary": summary}, cases, 3, threshold) == rows
    assert rows[0]["pass"] is (triggers / 3 >= threshold)
    assert rows[1]["pass"] is (triggers / 3 < threshold)


def test_final_verdict_uses_requested_threshold(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = 0
    held: list[dict] = []

    def evaluate(eval_set: list[dict], **kwargs) -> dict:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _result(eval_set)
        held.extend(eval_set)
        observations = [QueryOutcome.triggered_ok(), QueryOutcome.not_triggered_ok()]
        rows, summary = _aggregate_results(
            {case["query"]: observations for case in eval_set},
            {case["query"]: case for case in eval_set}, kwargs["trigger_threshold"],
        )
        return {"results": rows, "summary": summary}

    output = _run(monkeypatch, tmp_path, evaluate, threshold=0.75)
    assert calls == 2
    assert output["held_out_score"] == f"{sum(not case['should_trigger'] for case in held)}/{len(held)}"
    assert not output["exit_reason"].startswith("infrastructure_failed")
