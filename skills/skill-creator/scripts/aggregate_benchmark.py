#!/usr/bin/env python3
"""
Aggregate individual run results into benchmark summary statistics.

Reads grading.json files from run directories and produces:
- run_summary with mean, stddev, min, max for each metric
- delta between with_skill and without_skill configurations

Usage:
    python aggregate_benchmark.py <benchmark_dir>

Example:
    python aggregate_benchmark.py benchmarks/2026-01-15T10-30-00/

The script supports two directory layouts:

    Workspace layout (from skill-creator iterations):
    <benchmark_dir>/
    └── eval-N/
        ├── with_skill/
        │   ├── run-1/grading.json
        │   └── run-2/grading.json
        └── without_skill/
            ├── run-1/grading.json
            └── run-2/grading.json

    Legacy layout (with runs/ subdirectory):
    <benchmark_dir>/
    └── runs/
        └── eval-N/
            ├── with_skill/
            │   └── run-1/grading.json
            └── without_skill/
                └── run-1/grading.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_TREE_ENTRIES = 4096


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _read_json_object(path: Path, root: Path) -> dict:
    """Read bounded regular JSON evidence, rejecting linked workspace inputs."""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Unconfined benchmark input: {path}")
    for component in (path, *path.parents):
        if component.is_symlink() or component.is_junction():
            raise ValueError(f"Linked benchmark input: {path}")
        if component == root:
            break
    if not path.is_file():
        raise ValueError(f"Expected regular input: {path}")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"Expected regular input: {path}")
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError(f"Benchmark input too large: {path}")
    def reject_constant(value: str):
        raise ValueError(f"Invalid JSON constant: {value}")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object,
                       parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


def _check_grade_summary(grading: dict) -> None:
    """Prevent a numeric summary from overriding recorded assertion outcomes."""
    if "expectations" not in grading:
        return  # Legacy summary-only records remain supported.
    rows = grading["expectations"]
    if not isinstance(rows, list):
        raise ValueError("Incomplete grade: expectations must be a list")
    if not rows:
        return  # Prepared-run validation rejects empty measured rubrics.
    from scripts.skill_test import validate_grading
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Incomplete grade: invalid expectation")
    texts = [row.get("text") for row in rows]
    if any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ValueError("Incomplete grade: invalid rubric")
    validate_grading(grading, texts)
    summary = grading.get("summary", {})
    if not isinstance(summary, dict):
        raise ValueError("Incomplete grade: expected summary object")
    passed = sum(row["passed"] for row in rows)
    undetermined = sum(row.get("verdict") == "UNDETERMINED" for row in rows)
    failed = len(rows) - passed - undetermined
    # Accept the legacy non-pass count on input, but publish disjoint outcomes.
    expected = {"passed": {passed}, "failed": {failed, failed + undetermined},
                "undetermined": {undetermined}, "total": {len(rows)}}
    for key, permitted in expected.items():
        if key in summary and (type(summary[key]) is not int or summary[key] not in permitted):
            raise ValueError("Grade summary conflicts with expectation judgments")
    rate = summary.get("pass_rate", passed / len(rows))
    if (type(rate) not in (int, float) or not 0 <= rate <= 1
            or not math.isclose(rate, passed / len(rows), abs_tol=0.005000001)):
        raise ValueError("Grade summary conflicts with expectation judgments")
    grading["summary"] = {**summary, "passed": passed, "failed": failed,
                          "undetermined": undetermined, "total": len(rows),
                          "pass_rate": passed / len(rows)}


def _measurement(value: object) -> int | float | None:
    """Use one validity policy for summary statistics and serialized run values."""
    if ((type(value) is int and 0 <= value < 2**63)
            or (type(value) is float and math.isfinite(value) and value >= 0)):
        return value
    return None


def calculate_stats(values: list) -> dict:
    """Calculate mean, stddev, min, max, and measured count n for a list of values.

    ``n`` is the number of values actually measured. ``n == 0`` with ``mean == 0``
    means "not measured" — distinct from a real measured zero (``n > 0``).
    """
    values = [measured for value in values if (measured := _measurement(value)) is not None]
    if not values:
        return {"mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0, "n": 0}

    n = len(values)
    mean = statistics.mean(values)
    stddev = statistics.stdev(values) if n > 1 else 0.0

    return {
        "mean": round(mean, 4),
        "stddev": round(stddev, 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "n": n,
    }


def load_run_results(benchmark_dir: Path, *, require_identity: bool = False) -> dict:
    """
    Load all run results from a benchmark directory.

    Returns dict keyed by config name (e.g. "with_skill"/"without_skill",
    or "new_skill"/"old_skill"), each containing a list of run results.
    """
    # Support both layouts: eval dirs directly under benchmark_dir, or under runs/
    benchmark_dir = Path(benchmark_dir).absolute()
    if benchmark_dir.is_symlink() or benchmark_dir.is_junction():
        raise ValueError("Linked benchmark workspace")
    visited = 0

    def directories(directory: Path, prefix: str = "") -> list[Path]:
        nonlocal visited
        if directory.is_symlink() or directory.is_junction():
            raise ValueError("Linked benchmark directory")
        found = []
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                if visited > MAX_TREE_ENTRIES:
                    raise ValueError("Benchmark tree entry allowance exceeded")
                path = Path(entry.path)
                if (entry.name.startswith(prefix) and entry.is_dir(follow_symlinks=False)
                        and not entry.is_symlink() and not path.is_junction()):
                    found.append(path)
        return sorted(found)

    runs_dir = benchmark_dir / "runs"
    if runs_dir.exists():
        search_dir = runs_dir
    else:
        search_dir = benchmark_dir

    results: dict[str, list] = {}
    run_ids: set[str] = set()

    for eval_idx, eval_dir in enumerate(directories(search_dir, "eval-")):
        metadata_path = eval_dir / "eval_metadata.json"
        if metadata_path.exists():
            try:
                eval_id = _read_json_object(metadata_path, benchmark_dir).get("eval_id", eval_idx)
            except (ValueError, OSError, RecursionError):
                eval_id = eval_idx
        else:
            try:
                eval_id = int(eval_dir.name.split("-")[1])
            except ValueError:
                eval_id = eval_idx

        # Discover config directories dynamically rather than hardcoding names
        for config_dir in directories(eval_dir):
            # Skip non-config directories (inputs, outputs, etc.)
            run_dirs = directories(config_dir, "run-")
            if not run_dirs:
                continue
            config = config_dir.name
            if config not in results:
                results[config] = []

            for run_dir in run_dirs:
                try:
                    if not re.fullmatch(r"run-\d+", run_dir.name):
                        raise ValueError("Invalid run name")
                    run_number = int(run_dir.name[4:])
                except (IndexError, ValueError):
                    print(f"Warning: Invalid run number in {run_dir}; skipping directory")
                    continue
                grading_file = run_dir / "grading.json"

                if not grading_file.exists():
                    print(f"Warning: grading.json not found in {run_dir}")
                    continue

                try:
                    grading = _read_json_object(grading_file, benchmark_dir)
                except (ValueError, OSError, RecursionError) as e:
                    print(f"Warning: Invalid JSON in {grading_file}: {e}")
                    continue
                if require_identity:
                    from scripts.authoring_eval import require_same_run, run_identity

                    identity = run_identity(run_dir / "outputs")
                    require_same_run(grading, identity)
                    if identity["run_id"] in run_ids:
                        raise ValueError(f"Duplicate prepared run identity for {run_dir}")
                    run_ids.add(identity["run_id"])
                    summary = grading.get("summary")
                    if not isinstance(grading.get("expectations"), list) or not isinstance(summary, dict) or (
                        {"passed", "failed", "total", "pass_rate"} - summary.keys()
                    ):
                        raise ValueError(f"Incomplete grade for {run_dir}")
                if require_identity and not grading.get("expectations"):
                    raise ValueError(f"Nonempty rubric required for prepared run {run_dir}")

                _check_grade_summary(grading)

                # Extract metrics
                result = {
                    "eval_id": eval_id,
                    "run_number": run_number,
                    "pass_rate": grading.get("summary", {}).get("pass_rate", 0.0),
                    "passed": grading.get("summary", {}).get("passed", 0),
                    "failed": grading.get("summary", {}).get("failed", 0),
                    "undetermined": grading.get("summary", {}).get("undetermined", 0),
                    "total": grading.get("summary", {}).get("total", 0),
                    # Model is None until instrumentation records it; the pairing
                    # guard treats all-None as "unverified" (warning), mixed as error.
                    "model": grading.get("model"),
                }
                if grading.get("run_id") or (run_dir / "run-identity.json").is_file():
                    result["prepared"] = True

                # Extract timing — check grading.json first, then sibling timing.json.
                # Missing stays None (never 0.0) so aggregation can tell an unmeasured
                # run from a measured zero; see aggregate_results.
                timing = grading.get("timing", {})
                result["time_seconds"] = timing.get("total_duration_seconds")
                result["tokens"] = None
                timing_file = run_dir / "timing.json"
                if (result["time_seconds"] is None or result["tokens"] is None) and timing_file.exists():
                    try:
                        timing_data = _read_json_object(timing_file, benchmark_dir)
                        if isinstance(timing_data, dict):
                            if result["time_seconds"] is None:
                                result["time_seconds"] = timing_data.get("total_duration_seconds")
                            if timing_data.get("total_tokens") is not None:
                                result["tokens"] = timing_data["total_tokens"]
                        else:
                            print(f"Warning: Invalid timing record in {timing_file}: expected a JSON object; ignoring record")
                    except (ValueError, OSError, RecursionError) as e:
                        print(f"Warning: Invalid JSON in {timing_file}: {e}; timing/tokens left unmeasured")

                # Extract metrics if available — missing stays None, not 0.
                metrics = grading.get("execution_metrics", {})
                result["tool_calls"] = metrics.get("total_tool_calls")
                result["errors"] = metrics.get("errors_encountered", 0)
                for metric in ("time_seconds", "tokens", "tool_calls", "errors"):
                    result[metric] = _measurement(result[metric])

                # Extract expectations — viewer requires fields: text, passed, evidence
                raw_expectations = grading.get("expectations", [])
                for exp in raw_expectations:
                    if "text" not in exp or "passed" not in exp:
                        print(f"Warning: expectation in {grading_file} missing required fields (text, passed, evidence): {exp}")
                result["expectations"] = raw_expectations
                result["blinding"] = grading.get("blinding") or "unknown"

                # Extract notes from user_notes_summary
                notes_summary = grading.get("user_notes_summary", {})
                notes = []
                notes.extend(notes_summary.get("uncertainties", []))
                notes.extend(notes_summary.get("needs_review", []))
                notes.extend(notes_summary.get("workarounds", []))
                result["notes"] = notes

                results[config].append(result)

    return results


def validate_benchmark_pairing(results: dict, *, expected_conditions=None) -> tuple[list[str], list[str]]:
    """Reject improperly paired benchmark inputs before aggregation.

    Returns (errors, warnings).  Errors mean the conditions are not comparable and
    must not be aggregated; a silent cross-experiment comparison is the failure mode
    this guards against.  Enforces four dimensions:

      1. Task sets      — each condition must cover the exact same eval_id set.
      2. Conditions     — expected labels present, each with equal per-eval run counts.
      3. Rubric version — the expectation-text set per eval must match across conditions.
      4. Model config   — models must agree; unrecorded models warn (comparability
                          unverified) and upgrade to an error once a model is recorded.
    """
    from collections import Counter

    errors: list[str] = []
    warnings: list[str] = []
    conditions = sorted(results)

    if expected_conditions is not None:
        missing = sorted(set(expected_conditions) - set(conditions))
        extra = sorted(set(conditions) - set(expected_conditions))
        if missing:
            errors.append(f"missing expected condition(s): {missing}")
        if extra:
            errors.append(f"unexpected condition(s) not in the benchmark design: {extra}")

    if len(conditions) < 2:
        errors.append("need at least two conditions to compare")
        return errors, warnings

    ref = conditions[0]
    eval_ids = {c: {r["eval_id"] for r in results[c]} for c in conditions}
    ref_ids = eval_ids[ref]

    # 1. Task sets must be identical across conditions.
    for c in conditions[1:]:
        if eval_ids[c] != ref_ids:
            errors.append(
                f"task-set mismatch: '{c}' evals {sorted(eval_ids[c])} != "
                f"'{ref}' evals {sorted(ref_ids)}"
            )

    # 2. Per-eval run counts must be equal across conditions.
    counts = {c: Counter(r["eval_id"] for r in results[c]) for c in conditions}
    all_ids = set().union(*(set(counts[c]) for c in conditions))
    for eid in sorted(all_ids):
        ns = {c: counts[c].get(eid, 0) for c in conditions}
        if len(set(ns.values())) > 1:
            errors.append(f"unequal run counts for eval {eid}: {ns}")

    # 3. Every run of an eval must use the same rubric, within and across
    # conditions. A union would conceal runs grading different assertions.
    rubrics: dict = {}
    for condition in conditions:
        for run in results[condition]:
            eid = run["eval_id"]
            texts = {e.get("text") for e in run.get("expectations", []) if isinstance(e, dict)}
            if eid not in rubrics:
                rubrics[eid] = (condition, texts)
            elif texts != rubrics[eid][1]:
                errors.append(
                    f"rubric mismatch for eval {eid}: run {run.get('run_number', '?')} "
                    f"in '{condition}' differs from the reference run in '{rubrics[eid][0]}'"
                )

    # 4. Model configuration.
    models = set()
    for c in conditions:
        models |= {r.get("model") for r in results[c]}
    recorded = {m for m in models if m is not None}
    if not recorded:
        warnings.append("model not recorded in any run; model comparability could not be verified")
    elif len(recorded) > 1 or None in models:
        errors.append(f"model configuration mismatch across conditions: {sorted(str(m) for m in models)}")

    return errors, warnings


def aggregate_results(results: dict) -> dict:
    """
    Aggregate run results into summary statistics.

    Returns run_summary with stats for each configuration and delta.
    """
    run_summary = {}
    configs = list(results.keys())
    if set(configs) == {"with_skill", "old_skill"}:
        configs = ["with_skill", "old_skill"]

    for config in configs:
        runs = results.get(config, [])

        if not runs:
            empty = {"mean": 0.0, "stddev": 0.0, "min": 0.0, "max": 0.0, "n": 0}
            run_summary[config] = {
                "pass_rate": dict(empty),
                "time_seconds": dict(empty),
                "tokens": dict(empty),
            }
            continue

        # calculate_stats drops None, so missing measurements are excluded from the
        # mean rather than silently counted as zeros.
        pass_rates = [r["pass_rate"] for r in runs]
        times = [r.get("time_seconds") for r in runs]
        tokens = [r.get("tokens") for r in runs]

        run_summary[config] = {
            "pass_rate": calculate_stats(pass_rates),
            "time_seconds": calculate_stats(times),
            "tokens": calculate_stats(tokens)
        }

    # Calculate delta between the first two configs (if two exist)
    if len(configs) >= 2:
        primary = run_summary.get(configs[0], {})
        baseline = run_summary.get(configs[1], {})
    else:
        primary = run_summary.get(configs[0], {}) if configs else {}
        baseline = {}

    # Only report a delta for a metric measured in BOTH configs (n > 0). Using
    # .get("mean", 0) unconditionally would fabricate a "+0.00" for a metric that
    # was never measured (or for a single-config run with no baseline), collapsing
    # the not-measured vs measured-zero distinction. Omitting the key makes the
    # viewer and markdown render it as "not measured".
    run_summary["delta"] = {}
    for metric, fmt in (("pass_rate", "{:+.2f}"), ("time_seconds", "{:+.1f}"), ("tokens", "{:+.0f}")):
        primary_stat = primary.get(metric, {})
        baseline_stat = baseline.get(metric, {})
        if primary_stat.get("n", 0) > 0 and baseline_stat.get("n", 0) > 0:
            run_summary["delta"][metric] = fmt.format(primary_stat["mean"] - baseline_stat["mean"])

    return run_summary


def validate_authoring_plan(results: dict, plan: dict, model: str) -> None:
    """Require complete model-matched pairs and grades for the planned rubrics."""
    if model not in plan["models"] or not plan["eval_ids"] or plan["baseline"] not in {"old_skill", "without_skill"}:
        raise ValueError("Invalid authoring plan or execution model")
    conditions = ["with_skill", plan["baseline"]]
    errors, _ = validate_benchmark_pairing(results, expected_conditions=conditions)
    expected = sorted(plan["eval_ids"])
    rubrics = plan.get("rubrics", {})
    if set(rubrics) != {str(eval_id) for eval_id in expected}:
        raise ValueError("Authoring plan must contain a rubric for each planned case")
    if not all(rubrics.values()):
        raise ValueError("Authoring plan must contain a nonempty rubric for each planned case")
    for condition in conditions:
        runs = results.get(condition, [])
        if sorted(run["eval_id"] for run in runs) != expected or any(
            run["model"] != model for run in runs
        ):
            errors.append(f"{condition} must contain one graded run for each planned case on {model}")
        for run in runs:
            rows = run["expectations"]
            texts = [row.get("text") for row in rows if isinstance(row, dict)
                     and isinstance(row.get("text"), str) and row["text"].strip()
                     and type(row.get("passed")) is bool
                     and isinstance(row.get("evidence"), str) and row["evidence"].strip()
                     and ("verdict" not in row or (row["verdict"] in ("PASS", "FAIL", "UNDETERMINED")
                          and row["passed"] == (row["verdict"] == "PASS")))]
            rubric = rubrics.get(str(run["eval_id"]))
            if (len(texts) != len(rows) or len(set(texts)) != len(texts)
                    or rubric is None or set(texts) != set(rubric)):
                errors.append(f"{condition} has missing, duplicate or unexpected grades for case {run['eval_id']}")
                continue
            passed = sum(row["passed"] for row in rows)
            failed = len(rows) - passed
            undetermined = sum(row.get("verdict") == "UNDETERMINED" for row in rows)
            if undetermined:
                errors.append(f"{condition} requires human review for case {run['eval_id']}")
            expected_rate = passed / len(rows) if rows else 0.0
            if (run["passed"] != passed or run["total"] != len(rows)
                    or run["failed"] not in {failed, failed - undetermined}
                    or not math.isclose(run["pass_rate"], expected_rate, abs_tol=0.005000001)):
                errors.append(f"{condition} has an inconsistent summary for case {run['eval_id']}")
    if errors:
        raise ValueError("; ".join(errors))


def generate_benchmark(benchmark_dir: Path, skill_name: str = "", skill_path: str = "",
                       *, authoring_plan: dict | None = None, model: str = "") -> dict:
    """
    Generate complete benchmark.json from run results.
    """
    results = load_run_results(benchmark_dir, require_identity=authoring_plan is not None)
    if any(run.get("prepared") and not run["expectations"]
           for runs in results.values() for run in runs):
        raise ValueError("Nonempty rubric required for prepared runs")
    if any(row.get("verdict") == "UNDETERMINED"
           for runs in results.values() for run in runs for row in run["expectations"]
           if isinstance(row, dict)):
        raise ValueError("Resolve undetermined grades before generating a benchmark")
    if authoring_plan is not None:
        validate_authoring_plan(results, authoring_plan, model)
    elif len(results) >= 2:
        # Plain comparisons are checked here. Authoring plans use the stricter
        # check above. A single condition stays a summary and is not a comparison.
        errors, warnings = validate_benchmark_pairing(results)
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        if errors:
            raise ValueError("Invalid benchmark pairing: " + "; ".join(errors))
    run_summary = aggregate_results(results)

    # Build runs array for benchmark.json
    runs = []
    for config in results:
        for result in results[config]:
            runs.append({
                "eval_id": result["eval_id"],
                "configuration": config,
                "run_number": result["run_number"],
                "blinding": result["blinding"],
                "result": {
                    "pass_rate": result["pass_rate"],
                    "passed": result["passed"],
                    "failed": result["failed"],
                    "total": result["total"],
                    # Unmeasured metrics serialize as null (not 0): the viewer excludes
                    # null via `!= null`, so its recomputed averages — like run_summary —
                    # never count a missing run as a measured zero.
                    "time_seconds": result.get("time_seconds"),
                    "tokens": result.get("tokens"),
                    "tool_calls": result.get("tool_calls"),
                    "errors": result.get("errors"),
                },
                "expectations": result["expectations"],
                "notes": result["notes"]
            })

    # Determine eval IDs from results
    eval_ids = sorted(set(
        r["eval_id"]
        for config in results.values()
        for r in config
    ))

    run_counts = {
        sum(run["eval_id"] == eval_id for run in configuration)
        for configuration in results.values() for eval_id in eval_ids
    }
    benchmark = {
        "metadata": {
            "skill_name": skill_name or "<skill-name>",
            "skill_path": skill_path or "<path/to/skill>",
            "executor_model": "<model-name>",
            "analyzer_model": "<model-name>",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "evals_run": eval_ids,
            "runs_per_configuration": next(iter(run_counts)) if len(run_counts) == 1 else None
        },
        "runs": runs,
        "run_summary": run_summary,
        "notes": []  # To be filled by analyzer
    }

    return benchmark


def _format_measured(stat: object, *, scale: float = 1, digits: int = 1, suffix: str = "") -> str:
    """Render a summary cell. An explicit n of 0 is not measured. A stat that
    only has mean and stddev, as in the published benchmark schema, is measured."""
    if not isinstance(stat, dict) or "mean" not in stat or stat.get("n") == 0:
        return "—"
    mean = float(stat.get("mean", 0)) * scale
    stddev = float(stat.get("stddev", 0)) * scale
    return f"{mean:.{digits}f}{suffix} ± {stddev:.{digits}f}{suffix}"


def _format_delta(value: object, *, suffix: str = "") -> str:
    """Render a delta. A missing key stays an em dash, with no unit glued on."""
    if not isinstance(value, str) or not value:
        return "—"
    return f"{value}{suffix}"


def generate_markdown(benchmark: dict) -> str:
    """Generate human-readable benchmark.md from benchmark data."""
    metadata = benchmark["metadata"]
    count = metadata["runs_per_configuration"]
    run_count_text = "run counts vary by case and configuration" if count is None else f"{count} runs each per configuration"
    run_summary = benchmark["run_summary"]

    # Determine config names (excluding "delta")
    configs = [k for k in run_summary if k != "delta"]
    config_a = configs[0] if len(configs) >= 1 else "config_a"
    config_b = configs[1] if len(configs) >= 2 else "config_b"
    label_a = config_a.replace("_", " ").title()
    label_b = config_b.replace("_", " ").title()

    lines = [
        f"# Skill Benchmark: {metadata['skill_name']}",
        "",
        f"**Model**: {metadata['executor_model']}",
        f"**Date**: {metadata['timestamp']}",
        f"**Evals**: {', '.join(map(str, metadata['evals_run']))} ({run_count_text})",
        "",
        "## Summary",
        "",
        f"| Metric | {label_a} | {label_b} | Delta |",
        "|--------|------------|---------------|-------|",
    ]

    a_summary = run_summary.get(config_a, {})
    b_summary = run_summary.get(config_b, {})
    delta = run_summary.get("delta", {})

    # Format pass rate
    lines.append("| Pass Rate | "
                 + _format_measured(a_summary.get("pass_rate"), scale=100, digits=0, suffix="%")
                 + " | "
                 + _format_measured(b_summary.get("pass_rate"), scale=100, digits=0, suffix="%")
                 + f" | {_format_delta(delta.get('pass_rate'))} |")
    lines.append("| Time | "
                 + _format_measured(a_summary.get("time_seconds"), digits=1, suffix="s")
                 + " | "
                 + _format_measured(b_summary.get("time_seconds"), digits=1, suffix="s")
                 + f" | {_format_delta(delta.get('time_seconds'), suffix='s')} |")
    lines.append("| Tokens | "
                 + _format_measured(a_summary.get("tokens"), digits=0)
                 + " | "
                 + _format_measured(b_summary.get("tokens"), digits=0)
                 + f" | {_format_delta(delta.get('tokens'))} |")

    # Notes section
    if benchmark.get("notes"):
        lines.extend([
            "",
            "## Notes",
            ""
        ])
        for note in benchmark["notes"]:
            lines.append(f"- {note}")

    return "\n".join(lines)


def main():
    """Aggregate benchmark runs into JSON and Markdown reports from CLI options."""
    parser = argparse.ArgumentParser(
        description="Aggregate benchmark run results into summary statistics"
    )
    parser.add_argument(
        "benchmark_dir",
        type=Path,
        help="Path to the benchmark directory"
    )
    parser.add_argument(
        "--skill-name",
        default="",
        help="Name of the skill being benchmarked"
    )
    parser.add_argument(
        "--skill-path",
        default="",
        help="Path to the skill being benchmarked"
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        help="Output path for benchmark.json (default: <benchmark_dir>/benchmark.json)"
    )
    parser.add_argument("--authoring-plan", type=Path, help="Preflight JSON for a paired authoring iteration")
    parser.add_argument("--model", default="", help="Execution model when validating an authoring plan")

    args = parser.parse_args()

    if not args.benchmark_dir.exists():
        print(f"Directory not found: {args.benchmark_dir}")
        sys.exit(1)

    # Generate benchmark
    try:
        plan = json.loads(args.authoring_plan.read_text(encoding="utf-8")) if args.authoring_plan else None
        if args.authoring_plan and not isinstance(plan, dict):
            raise ValueError("Expected an authoring plan object")
        benchmark = generate_benchmark(args.benchmark_dir, args.skill_name, args.skill_path,
                                       authoring_plan=plan, model=args.model)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"Benchmark: {exc}\n")

    # Determine output paths
    output_json = args.output or (args.benchmark_dir / "benchmark.json")
    output_md = output_json.with_suffix(".md")

    # Write benchmark.json
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(benchmark, f, indent=2)
    print(f"Generated: {output_json}")

    # Write benchmark.md
    markdown = generate_markdown(benchmark)
    with open(output_md, "w", encoding="utf-8") as f:
        f.write(markdown)
    print(f"Generated: {output_md}")

    # Print summary
    run_summary = benchmark["run_summary"]
    configs = [k for k in run_summary if k != "delta"]
    delta = run_summary.get("delta", {})

    print(f"\nSummary:")
    for config in configs:
        pr = run_summary[config]["pass_rate"]
        label = config.replace("_", " ").title()
        if pr.get("n") == 0:
            print(f"  {label}: not measured")
        else:
            print(f"  {label}: {pr['mean']*100:.1f}% pass rate")
    print(f"  Delta:         {delta.get('pass_rate', '—')}")


if __name__ == "__main__":
    main()
