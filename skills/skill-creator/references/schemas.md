# JSON Schemas

This document defines the JSON schemas used by skill-creator.

---

## evals.json

Defines the evals for a skill. Located at `evals/evals.json` within the skill directory.

```json
{
  "skill_name": "example-skill",
  "target_model": "sonnet",
  "evals": [
    {
      "id": 1,
      "prompt": "User's example prompt",
      "expected_output": "Description of expected result",
      "files": ["evals/files/sample1.pdf"],
      "assertions": [
        "The output includes X",
        "The skill used script Y"
      ]
    }
  ]
}
```

**Fields:**
- `skill_name`: Name matching the skill's frontmatter
- `target_model` (optional): Model tier the skill targets (`haiku`, `sonnet`, `opus`, `fable`). When present, passed to the grader subagent's spawn prompt. Defaults to `sonnet` when absent.
- `evals[].id`: Unique integer identifier
- `evals[].prompt`: The task to execute
- `evals[].expected_output`: Human-readable description of success
- `evals[].files`: Optional list of input file paths (relative to skill root)
- `evals[].assertions`: List of verifiable statements. Older suites may use `expectations`.

---

## history.json

Tracks version progression in Improve mode. Located at workspace root.

```json
{
  "started_at": "2026-01-15T10:30:00Z",
  "skill_name": "pdf",
  "current_best": "v2",
  "iterations": [
    {
      "version": "v0",
      "parent": null,
      "expectation_pass_rate": 0.65,
      "grading_result": "baseline",
      "is_current_best": false
    },
    {
      "version": "v1",
      "parent": "v0",
      "expectation_pass_rate": 0.75,
      "grading_result": "won",
      "is_current_best": false
    },
    {
      "version": "v2",
      "parent": "v1",
      "expectation_pass_rate": 0.85,
      "grading_result": "won",
      "is_current_best": true
    }
  ]
}
```

**Fields:**
- `started_at`: ISO timestamp of when improvement started
- `skill_name`: Name of the skill being improved
- `current_best`: Version identifier of the best performer
- `iterations[].version`: Version identifier (v0, v1, ...)
- `iterations[].parent`: Parent version this was derived from
- `iterations[].expectation_pass_rate`: Pass rate from grading
- `iterations[].grading_result`: "baseline", "won", "lost", or "tie"
- `iterations[].is_current_best`: Whether this is the current best version

---

## grading.json

Output from the grader agent. Located at `<run-dir>/grading.json`.

```json
{
  "expectations": [
    {
      "text": "The output includes the name 'John Smith'",
      "passed": true,
      "evidence": "Found in transcript Step 3: 'Extracted names: John Smith, Sarah Johnson'"
    },
    {
      "text": "The spreadsheet has a SUM formula in cell B10",
      "passed": false,
      "evidence": "No spreadsheet was created. The output was a text file."
    }
  ],
  "summary": {
    "passed": 2,
    "failed": 1,
    "total": 3,
    "pass_rate": 0.67
  },
  "execution_metrics": {
    "tool_calls": {
      "Read": 5,
      "Write": 2,
      "Bash": 8
    },
    "total_tool_calls": 15,
    "total_steps": 6,
    "errors_encountered": 0,
    "output_chars": 12450,
    "transcript_chars": 3200
  },
  "timing": {
    "executor_duration_seconds": 165.0,
    "grader_duration_seconds": 26.0,
    "total_duration_seconds": 191.0
  },
  "claims": [
    {
      "claim": "The form has 12 fillable fields",
      "type": "factual",
      "verified": true,
      "evidence": "Counted 12 fields in field_info.json"
    }
  ],
  "user_notes_summary": {
    "uncertainties": ["Used 2023 data, may be stale"],
    "needs_review": [],
    "workarounds": ["Fell back to text overlay for non-fillable fields"]
  },
  "eval_feedback": {
    "suggestions": [
      {
        "assertion": "The output includes the name 'John Smith'",
        "reason": "A hallucinated document that mentions the name would also pass"
      }
    ],
    "overall": "Assertions check presence but not correctness."
  }
}
```

**Fields:**
- `expectations[]`: Graded expectations with evidence
- `summary`: Aggregate pass/fail counts
- `execution_metrics`: Tool usage and output size (from executor's metrics.json)
- `timing`: Wall clock timing (from timing.json)
- `claims`: Extracted and verified claims from the output
- `user_notes_summary`: Issues flagged by the executor
- `eval_feedback`: (optional) Improvement suggestions for the evals, only present when the grader identifies issues worth raising

---

## metrics.json

Output from the executor agent. Located at `<run-dir>/outputs/metrics.json`.

```json
{
  "tool_calls": {
    "Read": 5,
    "Write": 2,
    "Bash": 8,
    "Edit": 1,
    "Glob": 2,
    "Grep": 0
  },
  "total_tool_calls": 18,
  "total_steps": 6,
  "files_created": ["filled_form.pdf", "field_values.json"],
  "errors_encountered": 0,
  "output_chars": 12450,
  "transcript_chars": 3200
}
```

**Fields:**
- `tool_calls`: Count per tool type
- `total_tool_calls`: Sum of all tool calls
- `total_steps`: Number of major execution steps
- `files_created`: List of output files created
- `errors_encountered`: Number of errors during execution
- `output_chars`: Total character count of output files
- `transcript_chars`: Character count of transcript

---

## timing.json

Wall clock timing for a run. Located at `<run-dir>/timing.json`.

**How to capture:** When a subagent task completes, the task notification includes `total_tokens` and `duration_ms`. Save these immediately — they are not persisted anywhere else and cannot be recovered after the fact.

```json
{
  "total_tokens": 84852,
  "duration_ms": 23332,
  "total_duration_seconds": 23.3,
  "executor_start": "2026-01-15T10:30:00Z",
  "executor_end": "2026-01-15T10:32:45Z",
  "executor_duration_seconds": 165.0,
  "grader_start": "2026-01-15T10:32:46Z",
  "grader_end": "2026-01-15T10:33:12Z",
  "grader_duration_seconds": 26.0
}
```

---

## benchmark.json

Output from Benchmark mode. Located at `benchmarks/<timestamp>/benchmark.json`.

```json
{
  "metadata": {
    "skill_name": "pdf",
    "skill_path": "/path/to/pdf",
    "executor_model": "claude-sonnet-5-5",
    "analyzer_model": "claude-fable-5-2",
    "timestamp": "2026-01-15T10:30:00Z",
    "evals_run": [1, 2, 3],
    "runs_per_configuration": 3
  },

  "runs": [
    {
      "eval_id": 1,
      "eval_name": "Ocean",
      "configuration": "with_skill",
      "run_number": 1,
      "result": {
        "pass_rate": 0.85,
        "passed": 6,
        "failed": 1,
        "total": 7,
        "time_seconds": 42.5,
        "tokens": 3800,
        "tool_calls": 18,
        "errors": 0
      },
      "expectations": [
        {"text": "...", "passed": true, "evidence": "..."}
      ],
      "notes": [
        "Used 2023 data, may be stale",
        "Fell back to text overlay for non-fillable fields"
      ]
    }
  ],

  "run_summary": {
    "with_skill": {
      "pass_rate": {"mean": 0.85, "stddev": 0.05, "min": 0.80, "max": 0.90},
      "time_seconds": {"mean": 45.0, "stddev": 12.0, "min": 32.0, "max": 58.0},
      "tokens": {"mean": 3800, "stddev": 400, "min": 3200, "max": 4100}
    },
    "without_skill": {
      "pass_rate": {"mean": 0.35, "stddev": 0.08, "min": 0.28, "max": 0.45},
      "time_seconds": {"mean": 32.0, "stddev": 8.0, "min": 24.0, "max": 42.0},
      "tokens": {"mean": 2100, "stddev": 300, "min": 1800, "max": 2500}
    },
    "delta": {
      "pass_rate": "+0.50",
      "time_seconds": "+13.0",
      "tokens": "+1700"
    }
  },

  "notes": [
    "Assertion 'Output is a PDF file' passes 100% in both configurations - may not differentiate skill value",
    "Eval 3 shows high variance (50% ± 40%) - may be flaky or model-dependent",
    "Without-skill runs consistently fail on table extraction expectations",
    "Skill adds 13s average execution time but improves pass rate by 50%"
  ]
}
```

**Fields:**
- `metadata`: Information about the benchmark run
  - `skill_name`: Name of the skill
  - `timestamp`: When the benchmark was run
  - `evals_run`: List of eval names or IDs
  - `runs_per_configuration`: Uniform number of runs per case and configuration, or null when counts vary
- `runs[]`: Individual run results
  - `eval_id`: Numeric eval identifier
  - `eval_name`: Human-readable eval name (used as section header in the viewer)
  - `configuration`: Must be `"with_skill"` or `"without_skill"` (the viewer uses this exact string for grouping and color coding)
  - `run_number`: Integer run number (1, 2, 3...)
  - `result`: Nested object with `pass_rate`, `passed`, `total`, `time_seconds`, `tokens`, `errors`
- `run_summary`: Statistical aggregates per configuration
  - `with_skill` / `without_skill`: Each contains `pass_rate`, `time_seconds`, `tokens` objects with `mean` and `stddev` fields
  - `delta`: Difference strings like `"+0.50"`, `"+13.0"`, `"+1700"`. A metric key is
    present only when both configurations measured it (`n > 0`); an unmeasured metric is
    omitted rather than reported as a fabricated `"+0.00"`, so `delta` may carry fewer
    than three keys. A summary stat with `n == 0` is also not measured. Consumers
    render either case as "not measured", not as a numeric zero.
- `notes`: Freeform observations from the analyzer

**Important:** The viewer reads these field names exactly. Using `config` instead of `configuration`, or putting `pass_rate` at the top level of a run instead of nested under `result`, will cause the viewer to show empty/zero values. Always reference this schema when generating benchmark.json manually.

---

## comparison.json

Output from blind comparator. Located at `<grading-dir>/comparison-N.json`.

```json
{
  "winner": "A",
  "reasoning": "Output A provides a complete solution with proper formatting and all required fields. Output B is missing the date field and has formatting inconsistencies.",
  "rubric": {
    "A": {
      "content": {
        "correctness": 5,
        "completeness": 5,
        "accuracy": 4
      },
      "structure": {
        "organization": 4,
        "formatting": 5,
        "usability": 4
      },
      "content_score": 4.7,
      "structure_score": 4.3,
      "overall_score": 9.0
    },
    "B": {
      "content": {
        "correctness": 3,
        "completeness": 2,
        "accuracy": 3
      },
      "structure": {
        "organization": 3,
        "formatting": 2,
        "usability": 3
      },
      "content_score": 2.7,
      "structure_score": 2.7,
      "overall_score": 5.4
    }
  },
  "output_quality": {
    "A": {
      "score": 9,
      "strengths": ["Complete solution", "Well-formatted", "All fields present"],
      "weaknesses": ["Minor style inconsistency in header"]
    },
    "B": {
      "score": 5,
      "strengths": ["Readable output", "Correct basic structure"],
      "weaknesses": ["Missing date field", "Formatting inconsistencies", "Partial data extraction"]
    }
  },
  "expectation_results": {
    "A": {
      "passed": 4,
      "total": 5,
      "pass_rate": 0.80,
      "details": [
        {"text": "Output includes name", "passed": true}
      ]
    },
    "B": {
      "passed": 3,
      "total": 5,
      "pass_rate": 0.60,
      "details": [
        {"text": "Output includes name", "passed": true}
      ]
    }
  }
}
```

---

## analysis.json

Output from post-hoc analyzer. Located at `<grading-dir>/analysis.json`.

```json
{
  "comparison_summary": {
    "winner": "A",
    "winner_skill": "path/to/winner/skill",
    "loser_skill": "path/to/loser/skill",
    "comparator_reasoning": "Brief summary of why comparator chose winner"
  },
  "winner_strengths": [
    "Clear step-by-step instructions for handling multi-page documents",
    "Included validation script that caught formatting errors"
  ],
  "loser_weaknesses": [
    "Vague instruction 'process the document appropriately' led to inconsistent behavior",
    "No script for validation, agent had to improvise"
  ],
  "instruction_following": {
    "winner": {
      "score": 9,
      "issues": ["Minor: skipped optional logging step"]
    },
    "loser": {
      "score": 6,
      "issues": [
        "Did not use the skill's formatting template",
        "Invented own approach instead of following step 3"
      ]
    }
  },
  "improvement_suggestions": [
    {
      "priority": "high",
      "category": "instructions",
      "suggestion": "Replace 'process the document appropriately' with explicit steps",
      "expected_impact": "Would eliminate ambiguity that caused inconsistent behavior"
    }
  ],
  "transcript_insights": {
    "winner_execution_pattern": "Read skill -> Followed 5-step process -> Used validation script",
    "loser_execution_pattern": "Read skill -> Unclear on approach -> Tried 3 different methods"
  }
}
```

---

## SKILL.md metadata fields

Custom fields supported under the `metadata:` key in SKILL.md frontmatter.

| Field | Type | Description |
|-------|------|-------------|
| `schemaVersion` | integer | Schema version (required). See `migrate_skill.py` to upgrade. |
| `target_model` | string | Model tier the skill targets: `haiku`, `sonnet`, `opus`, or `fable`. Used by the grader to apply the appropriate standard. Defaults to `sonnet` when absent. |
| `lint_ignore` | list of strings | Rule IDs to suppress from `scripts/lint.py` output. Unknown entries emit an `unknown-lint-ignore` warning as typo protection. |

**`lint_ignore` example:**

```yaml
metadata:
  schemaVersion: "1"
  lint_ignore:
    - description-no-boundary   # internal skill, no collision risk
    - token-budget              # body length is intentional
```

**Known rule IDs:** `empty-body`, `description-length`, `description-no-trigger`,
`description-no-boundary`, `placeholder-description`, `token-budget`, `missing-example`,
`missing-reference-section`, `unwired-dependency`, `invalid-tool-name`,
`workflow-no-output`, `invalid-target-model`, `eval-file-missing`

## Paired authoring eval preflight and offline grading

Run these commands from the toolkit directory (`skills/skill-creator/`). Before
dispatching, validate the suite and list each target model with `--model`.
Use `--baseline <snapshot-directory>` for an existing skill and `--no-skill`
for a new one. Fixture paths in the suite are relative to `--fixtures`.

```bash
python -m scripts.authoring_eval preflight evals/evals.json --fixtures . --no-skill --model sonnet --max-dispatches 12 > authoring-plan.json
```

The report includes execution dispatches, maximum grader dispatches, their
combined ceiling, projected grader dispatches, and reviewed and residual
assertions per case. The projection assumes reviewed checks have usable outputs.
Set `--max-dispatches` to reject plans above your combined worst-case allowance.
These counts cover one planned pass, excluding retries and optional reviews.
They count agent dispatches and do not estimate provider calls, tokens, or money.

Keep the original assertion strings in the case's `assertions` list in
`evals/evals.json`. For a mechanically verifiable assertion, add an entry to
that case's optional `verifiers` object keyed by the exact assertion text.
Copy both fields into its `eval_metadata.json` for the grading commands.
Legacy case-level `expectations` is accepted when `assertions` is absent.
Finalize a nonempty rubric and rerun preflight before checking or merging.

Before setting `reviewed: true`, confirm the verifier covers the entire
assertion. Replay it on saved candidate and baseline outputs with independent
grades, including known passing and failing examples. Compare each assertion
result and the combined benchmark totals. If either differs, leave the
verifier unreviewed and keep independent grading for that assertion.

Example grading fields for one eval case:

```json
{
  "assertions": ["The summary counts two items", "CSV has two records", "The summary explains the changes"],
  "verifiers": {
    "The summary counts two items": {"reviewed": true, "kind": "json_value", "file": "summary.json", "pointer": "/count", "equals": 2},
    "CSV has two records": {"reviewed": true, "kind": "csv_rows", "file": "items.csv", "equals": 2}
  }
}
```

Before dispatch, reserve the output directory for each run. Preparation
fails if the run directory already exists. Use a fresh iteration for any
retried pair, and grade only completed executions.

```bash
python -m scripts.authoring_eval prepare with_skill/run-1 --model sonnet
```

A JSON verifier checks exact values at a JSON Pointer. A CSV verifier counts
data records after one header row. A `text_line` verifier looks for an exact,
case-sensitive line in a UTF-8 file. Set `equals` to the line without its
ending. LF and CRLF are equivalent. A leading UTF-8 BOM is ignored, and spaces matter. A lone carriage return is not a line separator.
The verifier records whether it found the line without copying its contents.
Verifier paths stay inside the individual
run's outputs directory. Missing or invalid evidence goes to the grader.
An observed value that differs from the reviewed expectation is a failure.

```bash
python -m scripts.authoring_eval check eval_metadata.json with_skill/run-1/outputs
python -m scripts.authoring_eval judge eval_metadata.json with_skill/run-1/outputs --producer my-skill --output with_skill/run-1/residual-grades.json
python -m scripts.authoring_eval compare eval_metadata.json with_skill/run-1/outputs without_skill/run-1/outputs --producer my-skill --output comparison.json
python -m scripts.authoring_eval merge eval_metadata.json with_skill/run-1/outputs --model sonnet --model-grades with_skill/run-1/residual-grades.json --output with_skill/run-1/grading.json
```

Replay against a saved independent grade from the same run before enabling a
verifier. Repeat for both sides, including known passes and failures. The
report lists matches, mismatches, unresolved checks, and projected grader
dispatches. The saved grade's top-level `run_id` and `model` must match
the independently recorded execution in `run-identity.json` next to its
outputs. Keep that grade in its own file. `merge` writes `grading.json` and
would replace a reference stored under that name. Historical grades without a
verified identity can still be viewed. Collect a fresh independently graded run
to qualify a verifier. Investigate every mismatch before marking a verifier reviewed.

```bash
python -m scripts.authoring_eval check eval_metadata.json with_skill/run-1/outputs --reference-grades with_skill/run-1/reference-grades.json
```

Dispatch the independent grader when the check report's `dispatch_grader`
is true. Give it only the `residual` strings and usual run evidence. Record
the run's `run_id` and execution `model` with the grader's `expectations`
object. Omit `--model-grades` when no dispatch is needed. Merge
rechecks the offline evidence and requires exactly one evidenced grade for
each assertion before writing `grading.json`. Apply the same checks to the
fresh baseline outputs. Pass the actual execution model on both sides. Keep full grading when independent claims or executor notes matter. Without reviewed verifiers, retain the usual full
grader workflow.
