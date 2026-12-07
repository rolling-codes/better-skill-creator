# Architecture and release reference

Root `AGENTS.md` and `CLAUDE.md` are the short contributor entry points and must stay identical. This document is the detailed architecture, workflow, and release reference. Update it when evaluation, packaging, review, or release behavior changes. The text below is the guidance that was current on `main` before the v3.8.0 candidate.

# Repository agent guidance

See [CI evidence and reproduction commands](CI.md) for the Windows/Ubuntu Python
matrix, independent validator reports, always-retained failure artifacts, and
post-build archive verification. CI-only helpers live in `.github/scripts/` and
do not change the runtime skill's source manifest.

This file provides shared guidance to Codex, Claude Code, and other coding agents.
AGENTS.md and CLAUDE.md mirror each other; keep their contents synchronized.
The plugin targets the real Claude Code runtime and `claude` CLI.

## What this is

A Claude Code **plugin** (`.claude-plugin/`) that wraps a single **meta-skill** at
`skills/skill-creator/`. The skill builds, tests, and iteratively improves *other* Claude Code
skills. It is a fork of Anthropic's `skill-creator`. The engine lives under
`skills/skill-creator/scripts/`; the repo root holds the plugin/marketplace manifests, docs, and
`bsc.py` — a thin human-facing CLI front-end over that engine (see Architecture).

## Commands

Dependencies: `pip install -r requirements.txt` (PyYAML; everything else is stdlib). Python 3.12+ is
the supported floor and the type-check target (`pyrightconfig.json`).

**The `bsc.py` front-end runs from the repo root** and is the recommended entry point for humans —
it wires the import root itself, then writes a timestamped JSON + markdown report under `runs/`:

```bash
python bsc.py doctor                    # prerequisite checks (Python, PyYAML, claude CLI); no model calls
python bsc.py new <name> --example release-notes   # scaffold a skill from examples/release-notes
python bsc.py check <skill-dir>         # structure + lint + static + semantic + review + dep-cycle checks
python bsc.py eval  <skill-dir> [--live --models haiku,sonnet,opus]   # trigger eval (needs claude CLI)
python bsc.py eval  <skill-dir> --grade-transcript <transcript>   # trigger eval, THEN grade expected_behavior.yaml (unlike skill_test --grade-only)
python bsc.py compare --candidate <candidate-results.json> --baseline <baseline-results.json>   # compare saved eval results
python bsc.py package <skill-dir>       # package a .skill into dist/ (packages a copy; never mutates source)
python bsc.py hooks install             # copy pre-commit hook into Git's resolved hooks directory
```

**The `scripts.*` modules are that engine, and run as modules with the CWD set to
`skills/skill-creator/`** (see Import root below). From that directory:

```bash
# Offline validators (fast, no network/model). Exit 0 = clean, 2 = warnings-only, 1 = blocking error.
python -m scripts.quick_validate .      # structural: frontmatter, required fields, lifecycle
python -m scripts.lint .                # content-quality + reference-wiring completeness
python -m scripts.static_analysis .     # dead references, orphaned files, unused tools, etc.
python -m scripts.review_gate .         # gate over review.yaml (see Review gate)
scripts/validate_all.sh .               # all of the above, then live trigger tests if `claude` is on PATH

# Tests (pure-Python; streaming tests use a fake subprocess, never a live `claude`)
python -m pytest tests/
python -m pytest tests/test_run_eval_stream.py::test_timeout    # single test

# Live trigger evals + behaviour grading (require the `claude` CLI + subprocess access)
python -m scripts.skill_test <skill-folder>                     # runs tests/should_(not_)trigger.yaml
python -m scripts.skill_test <skill-folder> --grade-transcript <transcript>              # trigger tests, THEN grade expected_behavior.yaml (grading skipped if triggers error / return code 1)
python -m scripts.skill_test <skill-folder> --grade-only --grade-transcript <transcript>  # grade behaviour only (skips triggers; one grader model call)

# Paired authoring evals: preflight/prepare/check/merge offline; judge/compare dispatch models. Not a bsc.py subcommand.
# preflight plans with-skill and baseline dispatches; prepare reserves a fresh run;
# check grades reviewed JSON/CSV/text_line assertions; merge writes grading.json beside outputs.
# Use --baseline <snapshot> instead of --no-skill when improving an existing skill.
# Pass --reference-grades to check before marking a verifier reviewed.
# If check reports residual assertions, pass independent grades for only those
# assertions. That file's run_id and model must match the prepared run.
# Omit --model-grades when check reports no residual assertions.
python -m scripts.authoring_eval preflight <evals.json> --fixtures <dir> --no-skill --model <model>
python -m scripts.authoring_eval prepare <run-dir> --model <model>
python -m scripts.authoring_eval check <eval_metadata.json> <outputs-dir>
python -m scripts.authoring_eval merge <eval_metadata.json> <outputs-dir> --model <model> --output <run-dir>/grading.json
python -m scripts.authoring_eval judge eval_metadata.json with_skill/run-1/outputs --producer my-skill --output with_skill/run-1/residual-grades.json
python -m scripts.authoring_eval compare eval_metadata.json with_skill/run-1/outputs without_skill/run-1/outputs --producer my-skill --output comparison.json
python -m scripts.authoring_eval merge <eval_metadata.json> <outputs-dir> --model <model> --model-grades <residual-grades.json> --output <run-dir>/grading.json

python -m scripts.run_loop --eval-set <eval.json> --skill-path <dir> --model <model>  # optimize the description

# Package a skill into a distributable .skill (runs the compiler pipeline; blocks on error findings)
python -m scripts.package_skill .

# From the repo root:
claude plugin validate .                # validate plugin.json + marketplace.json
```

**Exit-code convention across `run_eval` / `run_loop` / `skill_test`:** `0` = all passed, `1` =
execution/input/infrastructure error, `2` = completed but some expectations failed.

## Architecture (the parts that span multiple files)

**Import root.** `skills/skill-creator/scripts/` is a package; code imports siblings as
`from scripts.X import …` and expects the *parent* dir (`skills/skill-creator/`) on the path. Always
invoke as `python -m scripts.X` from `skills/skill-creator/` — running a script by file path breaks
imports. `pyrightconfig.json` (root and skill dir) and `.vscode/settings.json` encode the same root
for editors; `skill_test.py` runs the toolkit module from the toolkit dir while pointing `--skill-path`
at the (possibly external) target skill.

**Progressive-disclosure invariant.** Under Claude Code, a file not referenced from `SKILL.md` is
never loaded — so it effectively does not exist. This is enforced mechanically: dead and escaping
references are **errors** (they block packaging); orphaned files are **warnings** (exit 2), which CI and
packaging tolerate but which still mean Claude never sees the file:
- `static_analysis.py` flags an **orphaned file** (under `scripts/`, `agents/`, `references/` or
  `generators/`, unreferenced in SKILL.md) as a warning, and a **dead reference** (referenced but absent, or resolving outside the skill directory)
  as an error — runtime workspace outputs like
  `evals/evals.json` are exempted via `RUNTIME_OUTPUT_PREFIXES` in `analysis_config.py`.
- A referenced filename that matches the secret-file policy (`file_policy.SECRET_PATTERNS`,
  including `secrets.*`, `credentials`, and `*.key`) is a `secret-name-excluded` error in both
  `check` and `package`. Packaging still omits the file. The message names the pattern; it does
  not say the file is missing. The package report lists every policy-excluded path.
- `lint.py` enforces the reverse: every `skill.yaml` dependency must be linked from SKILL.md.
- Therefore the SKILL.md **Reference files** section, `skill.yaml` `dependencies`, and the files on
  disk must stay in sync. Keep SKILL.md within the ~500-line budget (environment/optimization docs are
  extracted to `references/`).

**Eval machinery (how "does the description trigger the skill?" is measured).** `run_eval.py` writes a
synthetic command file into the project's `.claude/commands/`, spawns `claude -p` per query (prompt
over **stdin**, output as stream-json read by a background reader thread + queue — do not reintroduce
`select` on the pipe; it is not portable), and classifies each run into a `QueryOutcome`
(`structured_logging.py`): a clean `triggered`/`not_triggered`, or a failure category
(`TIMEOUT`/`AUTHENTICATION`/`SUBPROCESS_CRASH`/`PARSING`). **A failed execution is never counted as a
pass** — trigger rate is computed over clean runs only, and `run_eval` surfaces `execution_error` per
query and `infrastructure_failed` in the summary. `run_loop.py` wraps eval + `improve_description.py`
into an optimization loop that **stops instead of optimizing when infrastructure fails**.
`tests_loader.py` normalizes every trigger-test file (bool or legacy `triggered`/`not_triggered`
labels, `prompt`/`query` aliases; rejects malformed, de-dupes) into the eval set.

**Control-query gate (invariant — do not revert).** `isolation_args()` in `claude_process.py`
intentionally omits `--setting-sources`. Passing `--setting-sources ""` clears project-level config
including `.claude/commands/`, hiding the synthetic command files from the spawned session so no query
ever triggers. Before the main eval loop, `run_eval.py` fires one control prompt that names the skill
description prefix; if it doesn't trigger, the run aborts with `infrastructure_failed: true`.

**Paired authoring grading.** `authoring_eval.py` supports paired with-skill and
baseline task evals. Preflight, prepare, check, and merge run offline; judge and
compare dispatch model calls. Reviewed
`json_value`, `csv_rows`, and `text_line` verifiers grade saved artifacts. Judge handles residual
assertions and compare makes optional blind pairwise judgments. The runner is separate from `bsc.py`.
`compare_eval` compares saved trigger
results. `skill_test --grade-transcript` grades `expected_behavior.yaml` from a transcript with one
grader call. Verifier fields live in `references/schemas.md`.

Transcript completeness requires activity, matched tool results, and a final Claude
`result` event with `subtype: success` and no error flag. Assistant `end_turn`, partial-stream
`message_stop`, and generic `stop`/`end`/`done` events do not establish session completion.
The supported capture ends at that result: trailing SDK diagnostics are conservatively
unverified, even when a full SDK consumer may legitimately receive them after the result.
Plain-text activity cannot verify capture completion. A supplied
incomplete transcript demotes every model PASS to UNDETERMINED; reviewed offline artifact
checks and paired output-only judging without a supplied transcript remain separate paths.
This result/turn distinction follows the [official Claude agent-loop lifecycle](https://code.claude.com/docs/en/agent-sdk/agent-loop#message-types);
the end-at-result restriction is this toolkit's conservative capture contract.

Tool IDs must be nonempty strings, each invocation must precede exactly one result,
and duplicate or orphan activity invalidates the capture. Matching covers top-level
tool events, legacy assistant `tool_calls`/tool-role results, and full Claude message
content blocks. Partial `stream_event` previews are ignored rather than counted again.
Empty assistant envelopes are not activity; assistant `is_error` flags or non-null
`error` fields invalidate the capture, while a matched failed tool result may be
recovered before session success.

**Compiler pipeline.** `compiler_context.py` (`CompilerContext`) + `pipeline.py`
(`StageRegistry.run_all`) + `scripts/stages/` run a staged quality gate (lint → semantic → dependency
→ repair → review → score → package) sharing one context. `package_skill.py` drives it and refuses to
package when error-severity findings remain after auto-repair.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:383091c976a7334c2cb744a46b3f7d3e1fb49a9e982c4cfbc632950e64786eec -->

**Independent review gate.** For substantial skill work, `review.py` records an
independent multi-agent review and adversarial completion gate in `review.yaml`.
Packaging and release require a current passing review. See
`references/independent-review.md`. After source changes, run
`python -m scripts.review restart .`, conduct the independent review, and record
each reviewer's report. Never just refresh the hashes under a required review.

For a narrow change, development validation accepts an explicit skip:
`activation.required: false` with a `reason`. A skip is bound to its recorded source manifest.

<!-- /coderabbit-ai-generated:v1 -->
`review_gate.py` always prints one summary line (`Review gate: passed/failed/skipped`); a skip
without a recorded reason is an error. `test_pipeline.py::test_review_stage_is_available_and_runs`
reads the live `review.yaml` — its assertions change after a `restart` (all 4 reports pending).

**`validate.py` is the unified gate.** It runs structural, lint, static-analysis,
review-gate, and score checks, and reports description confidence. CI runs
`quick_validate`, `lint`, `static_analysis`, and `review_gate` as separate checks;
it does not run the unified gate, its score threshold, or description-confidence checks.
The independent CI validator collector checks the review gate on PRs, main pushes, and scheduled runs. The full
pytest suite also asserts that the shipped skill has a current passing review, so a
stale or pending record fails PR tests as well as explicit validation. The pre-commit hook runs structure, lint, and the review
gate in one process (`python -m scripts.validate --commit`), plus pyright when a
Python file or `pyrightconfig.json` is staged.

**`metadata.target_model` takes a tier name**, not a model ID. Valid values: `fable`, `opus`,
`sonnet`, `haiku`. A full model ID (e.g. `claude-opus-4-8`) triggers `invalid-target-model`.

**Front-end vs engine.** `bsc.py` (repo root) is a deliberately thin wrapper: `ROOT` is the repo
root, it inserts `skills/skill-creator/` onto `sys.path` so it can `from scripts.X import …`, then
each subcommand (`doctor`/`new`/`check`/`eval`/`compare`/`package`/`hooks`) just orchestrates the same `scripts.*`
functions documented above and serializes the result to `runs/<timestamp>-<id>/{results.json,report.md}`.
`package` operates on a temp-dir **copy** (excluding `.git/.venv/__pycache__/.pytest_cache/runs/dist`)
and reports a fingerprint diff of any auto-repairs, so the source tree is never mutated. Keep logic in
`scripts.*`; `bsc.py` should stay a dispatch/serialize shell.

**Scaffolding generators.** `skills/skill-creator/generators/` is a separate package (run from the
toolkit dir as `python -m generators`) with a `GeneratorRegistry` mapping archetypes
(`default`, `python-skill`, `research`) to `Generator` subclasses (`generators/base.py`). Each
`scaffold()` emits a working SKILL.md + skill.yaml stub. `bsc.py new` is the example-based path
(copies `examples/release-notes`); the generators are the archetype-based path. Add an archetype by
subclassing `Generator` and registering it in `generators/__init__.py`.

**Agents** (`agents/*.md`) are subagent instruction files spawned during evals and reviews (grader,
comparator, analyzer, the reviewers, the completion-adversary) — not executable code.

## Work context — 9 November 2026

- Paired authoring preflight reports reviewed and residual assertions and projects grader dispatches. Its optional ceiling covers both executions and worst-case grading for a single pass.
- Reviewed UTF-8 line checks join the existing JSON and CSV checks. Offline fixture replay confirms matching benchmark outcomes while retaining both executions. It measures dispatch decisions on fixtures.


## Work context — 25 October 2026

### Published v3.7.0 and validation

- PR #78's near-miss workflow, model-aware comparisons, provenance checks,
  installed-CLI capability checks, and bounded Haiku/Sonnet canary shipped in
  v3.7.0. PR #79 aligned release metadata and documentation on main.
- The published release at that time was tag `v3.7.0` at `38b5347`. Hosted Tests runs
  `40107979823` and `40185684538` passed on that commit; use those as evidence
  for that revision only, not as a guarantee for later changes.
- A v3.7.1 documentation and release-metadata candidate had been prepared on
  `docs/v3.7.1-release-followup`. At the time, publication still awaited the
  protected-branch PR merge and explicit release creation.
- Earlier repair commit `8f4bb8c` and run `40095839453` are historical evidence.
  The CI failure was stale source-bound review evidence. Fresh independent
  outcome, scope, architecture, practices, and completion reports renewed it;
  all 141 manifest entries matched the reviewed source. Preserve the gate:
  never fix staleness by updating only hashes or removing the failing assertion.
- Local checks on the earlier repair used an isolated pytest basetemp. Git Bash's
  default python3 selected another installation without PyYAML; a local PATH adjustment selected
  Python 3.12. The local run was 928 passed, 28 skipped, one symlink-privilege
  test deselected. Hosted CI passed its configured Ubuntu and Windows suites.

### Behavior to preserve

- Candidate proposals stay outside measured suites until explicitly reviewed.
  Reject an empty post-deduplication promotion before writing; preserve output
  and return failure rather than reporting zero promoted cases as success.
- Compare front-end results per exact requested model identifier. Do not pool
  models or treat configured defaults as explicit identities. Warn about alias
  reproducibility; reject incomplete executions and known threshold mismatches.
- Doctor checks advertised CLI flags without model calls. It does not prove
  authentication, allowance, billing readiness, or live model access.
- The scheduled/release canary is four cases plus a discovery control per model,
  five calls each for Haiku and Sonnet. Normal PR checks skip it. Keep canary
  compatibility evidence separate from broad behavior/performance claims.
- Paired authoring grading stays on `scripts.authoring_eval` (`preflight`, `prepare`, `check`,
  `merge`). Only judge and compare dispatch a model. The runner is separate from `bsc.py`. Do not retarget those
  docs at `compare_eval` or `skill_test`.

### Documentation and rationale

- `docs/USER_GUIDE.md` is the complete usage and feature reference.
- `docs/WHATS_NEW.md` explains the published v3.7.0 user-facing changes.
- `decisions.md` records choices, alternatives, reasons, tradeoffs, and evidence.
- Root `CHANGELOG.md` is the maintained release ledger. Component changelogs and
  bundled release summaries are pointers or historical sources.
- Python 3.12+ is the supported floor. Use the front-end hook installer so Git's
  worktree/submodule/custom-hooks resolution is honored.
- Human documentation stays outside the runtime skill tree. Actual edits under
  the skill still require appropriate reference wiring and current review evidence.
- Keep AGENTS.md and CLAUDE.md synchronized. Update dated context and decisions
  when behavior or evidence changes; do not turn a one-run result into a guarantee.

## Releasing

Final archive creation scans the exact selected bytes with `scripts.credential_scan`,
including retained manifests and review records. Recognizable provider-token and
private-key formats block packaging before output creation; generic credential
assignments remain advisory in analysis. Source-provided ignore comments cannot
waive this check. See [packaging boundaries](SAFE_PACKAGING.md) and
[security research and follow-up criteria](SECURITY_RESEARCH.md).

Keep the release version synchronized across `.claude-plugin/plugin.json`,
`skills/skill-creator/skill.yaml`, the README badge and current-version line,
`bsc.VERSION`, and `pyproject.toml`; the top released heading and compare links
in `CHANGELOG.md` must match. `test_release_metadata.py` and the repository-level
metadata test enforce this contract. The root `LICENSE` is the repository license
for RollingCodes' work. It counts a same-product copy with the tests in that
file (release bytes, a checkout, the project names, 40 words, 20 source lines,
70 percent of `SKILL.md` and of 5 script files, or a wrapper) and allows sale
of a product that fails every test. The license text does not include another
license. The v3.7.4 release downloads include that license file. The
nested license remains for packaged skills. `main` is branch-protected: land
changes through a feature branch and PR. Run the documented offline gates and
`claude plugin validate .` before tagging.

## Local multi-vector security checks

Run `python security_audit.py --output security-results.json` from the repository
root to execute separate offline filesystem, process, evaluation, review, source,
viewer, reporting, portability and improvement suites with JUnit execution counts.
See root SECURITY.md for scope, independent-agent
review procedure, platform limitations and the distinction from OS sandboxing.
The runner clears ambient pytest options/plugins and uses bounded shared process
transport; errors and unavailable suites cannot count as passes.
