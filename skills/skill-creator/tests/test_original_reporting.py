"""Adversarial regressions for reporting hardening, preserving current interfaces."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys

import pytest

from scripts import aggregate_benchmark as benchmark
from scripts import improve_description as improver
from scripts import run_loop
from scripts.generate_report import generate_html


@pytest.mark.parametrize("field", ["best_score", "iterations_run", "train_size", "val_size", "held_size", "test_size"])
def test_report_summary_scalars_are_escaped(field: str) -> None:
    attack = '</pre><script>alert("x")</script><img src=x onerror=alert(1)>'
    rendered = generate_html({field: attack, "history": []})
    assert "<script>" not in rendered
    assert "<img" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "default-src 'none'" in rendered


def test_report_iteration_is_escaped() -> None:
    rendered = generate_html({"history": [{"iteration": "<script>x</script>", "description": "Safe"}]})
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered


@pytest.mark.parametrize("partition", ["train_results", "test_results"])
@pytest.mark.parametrize("field", ["triggers", "runs"])
def test_report_query_counts_are_escaped(partition: str, field: str) -> None:
    attack = '<img src=x onerror=alert(1)><script>x</script>'
    row = {"query": "demo", "triggers": 0, "runs": 1, "should_trigger": True, field: attack}
    rendered = generate_html({"history": [{"iteration": 1, partition: [row]}]})
    assert "<script>" not in rendered
    assert "<img" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "&lt;img" in rendered


@pytest.mark.parametrize("source", ['{"x": 1, "x": 2}', '{"x": NaN}', '{"x": Infinity}', '[]'])
def test_ambiguous_json_is_rejected(tmp_path: Path, source: str) -> None:
    path = tmp_path / "input.json"
    path.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError):
        benchmark._read_json_object(path, tmp_path)


def test_input_read_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "input.json"
    path.write_text('{"content":"large"}', encoding="utf-8")
    monkeypatch.setattr(benchmark, "MAX_JSON_BYTES", 1)
    with pytest.raises(ValueError, match="too large"):
        benchmark._read_json_object(path, tmp_path)


@pytest.mark.parametrize("summary", [{"pass_rate": 1.0}, {"passed": 1}, {"failed": 0}, {"total": 2}])
def test_summary_cannot_override_assertion_failure(tmp_path: Path, summary: dict) -> None:
    run = tmp_path / "eval-1/with_skill/run-1"
    run.mkdir(parents=True)
    (run / "grading.json").write_text(json.dumps({"expectations": [
        {"text": "Useful", "passed": False, "evidence": "Missing output"}
    ], "summary": summary}), encoding="utf-8")
    with pytest.raises(ValueError, match="conflicts"):
        benchmark.load_run_results(tmp_path)


def test_directory_scan_has_entry_allowance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for index in range(4):
        (tmp_path / f"eval-{index}").mkdir()
    monkeypatch.setattr(benchmark, "MAX_TREE_ENTRIES", 2)
    with pytest.raises(ValueError, match="entry allowance"):
        benchmark.load_run_results(tmp_path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO creation unavailable")
def test_fifo_is_rejected_before_open(tmp_path: Path) -> None:
    path = tmp_path / "grading.json"
    os.mkfifo(path)
    with pytest.raises(ValueError, match="regular"):
        benchmark._read_json_object(path, tmp_path)


def test_nonfinite_and_extreme_values_do_not_bias_metrics() -> None:
    stats = benchmark.calculate_stats([None, False, "0", -1, math.nan, math.inf, 10**1000, 0, 2])
    assert stats["n"] == 2
    assert stats["mean"] == 1


@pytest.mark.parametrize("legacy_failed", [1, 2])
def test_loaded_grades_keep_three_outcomes_disjoint(tmp_path: Path, legacy_failed: int) -> None:
    run = tmp_path / "eval-1/with_skill/run-1"
    run.mkdir(parents=True)
    rows = [{"text": verdict, "verdict": verdict, "evidence": "Observed outcome"}
            for verdict in ("PASS", "FAIL", "UNDETERMINED")]
    grading = {"expectations": rows, "summary": {
        "passed": 1, "failed": legacy_failed, "undetermined": 1, "total": 3,
        "pass_rate": 1 / 3}}
    (run / "grading.json").write_text(json.dumps(grading), encoding="utf-8")
    result = benchmark.load_run_results(tmp_path)["with_skill"][0]
    assert (result["passed"], result["failed"], result["undetermined"]) == (1, 1, 1)
    assert result["passed"] + result["failed"] + result["undetermined"] == result["total"]
    with pytest.raises(ValueError, match="Resolve undetermined"):
        benchmark.generate_benchmark(tmp_path)


def test_contradictory_undetermined_summary_is_rejected() -> None:
    grading = {"expectations": [{"text": "Unproven", "verdict": "UNDETERMINED",
                                 "evidence": "Missing evidence"}],
               "summary": {"undetermined": 0}}
    with pytest.raises(ValueError, match="conflicts"):
        benchmark._check_grade_summary(grading)


@pytest.mark.parametrize("invalid", [-1, False, "10", 2**63])
def test_emitted_measurements_match_summary_policy(tmp_path: Path, invalid: object) -> None:
    for index, duration in enumerate((10, invalid, 0), 1):
        run = tmp_path / f"eval-1/with_skill/run-{index}"
        run.mkdir(parents=True)
        (run / "grading.json").write_text(json.dumps({
            "timing": {"total_duration_seconds": duration},
            "execution_metrics": {"total_tool_calls": duration, "errors_encountered": duration}
        }), encoding="utf-8")
        (run / "timing.json").write_text(json.dumps({"total_tokens": duration}), encoding="utf-8")
    report = benchmark.generate_benchmark(tmp_path)
    for metric in ("time_seconds", "tokens", "tool_calls", "errors"):
        values = [run["result"][metric] for run in report["runs"]]
        assert values == [10, None, 0]
        if metric in ("time_seconds", "tokens"):
            summary = report["run_summary"]["with_skill"][metric]
            assert summary["n"] == 2
            assert summary["mean"] == sum(value for value in values if value is not None) / 2
    json.dumps(report, allow_nan=False)


def test_large_finite_metrics_do_not_overflow_statistics() -> None:
    stats = benchmark.calculate_stats([0.0, 1e308, 1e308])
    assert stats["n"] == 3
    assert math.isfinite(stats["mean"])
    assert math.isfinite(stats["stddev"])


@pytest.mark.parametrize("response", ["", " " * 5, "x" * 1025])
def test_optimizer_rejects_unusable_final_proposal(response: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(improver, "_call_claude", lambda *args, **kwargs: response)
    with pytest.raises(ValueError, match="1 to 1024"):
        improver.improve_description("demo", "body", "desc", {"results": [], "summary": {"passed": 0, "total": 1}}, [], "haiku")


@pytest.mark.parametrize("reason,scores,status", [
    ("max_iterations", {"best_train_score": "0/1"}, 2),
    ("no_new_candidate", {"best_train_score": "0/1", "best_val_score": "1/1"}, 2),
    ("all_passed", {"best_train_score": "1/1", "held_out_score": "0/1"}, 2),
    ("all_passed", {"best_train_score": "1/1", "best_val_score": "1/1", "held_out_score": "1/1"}, 0),
    ("infrastructure_failed (held-out)", {"best_train_score": "1/1"}, 1),
])
def test_cli_status_uses_selected_candidate_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 reason: str, scores: dict, status: int) -> None:
    suite = tmp_path / "eval.json"
    suite.write_text("[]", encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("---\nname: demo\ndescription: Description\n---\nBody", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["run_loop", "--eval-set", str(suite), "--skill-path", str(tmp_path),
                                     "--model", "haiku", "--report", "none"])
    monkeypatch.setattr(run_loop, "run_loop", lambda **kwargs: {"exit_reason": reason, **scores})
    with pytest.raises(SystemExit) as result:
        run_loop.main()
    assert result.value.code == status
