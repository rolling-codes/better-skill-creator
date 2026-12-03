# Repository Guidelines

## Project Structure & Module Organization

Better Skill Creator is a Claude Code plugin for authoring and evaluating skills. `bsc.py` is the root CLI; keep implementation logic in `skills/skill-creator/scripts/`. That skill directory also contains `generators/`, reviewer instructions in `agents/`, `references/`, `assets/`, and the HTML `eval-viewer/`. Tests live in `skills/skill-creator/tests/` and root `tests/`. Plugin manifests are in `.claude-plugin/`; contributor documentation belongs in `docs/`, and sample skills in `examples/`.

## Build, Test, and Development Commands

Use Python 3.12+. Run these from the repository root:

```bash
python -m pip install -r requirements.txt
python bsc.py doctor
python -m pytest skills/skill-creator/tests/ tests/ -v
python -m pyright --project .
python bsc.py check examples/release-notes
python bsc.py package skills/skill-creator
claude plugin validate .
```

These install dependencies, check prerequisites, run tests and type checks, validate an example, package a `.skill` into `dist/`, and validate plugin manifests. Install Pyright separately if unavailable; CI pins `pyright==1.1.414`. Run engine commands such as `python -m scripts.lint .` from `skills/skill-creator/`, never by script filepath. `python bsc.py eval <skill-dir>` previews evaluation; `--live` invokes Claude and requires authentication and available allowance.

## Coding Style & Naming Conventions

Use four-space Python indentation, `snake_case` functions/modules, and `PascalCase` classes. Match surrounding style and annotate new interfaces and pytest fixtures. Use explicit UTF-8 for text files. Run Pyright and the skill-specific lint/static-analysis modules; no general formatter is configured. Keep `SKILL.md` links, `skill.yaml` dependencies, and bundled files consistent.

## Testing Guidelines

Use pytest: name files `test_*.py` and functions `test_*`. Add regression tests for behavior changes, including malformed inputs and Windows portability. Mock Claude subprocesses in offline tests. CI runs Python 3.12 and 3.13 on Windows and Ubuntu; no numerical coverage threshold is configured. Use a fresh `--basetemp=<directory>` if the default temporary directory is inaccessible.

## Paired authoring evals

These run from `skills/skill-creator/` and are not a bsc.py subcommand. Preflight, prepare, check, and merge run offline; judge and compare dispatch model calls. `compare_eval` compares saved trigger results. `skill_test --grade-transcript` grades a transcript with one grader call.

```bash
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
```

## Commit & Pull Request Guidelines

Follow recent subjects such as `fix(eval-viewer): escape benchmark values`, `test: ...`, and `docs: ...`. Keep commits focused. Submit feature branches through PRs to protected `main`; explain behavior changes, link relevant issues, and report validation results. Include screenshots for viewer UI changes.

## Agent-Specific Instructions

Keep `AGENTS.md` and `CLAUDE.md` identical. Preserve source-bound review evidence; never bypass stale review gates by refreshing hashes alone. Consult [detailed architecture and release guidance](docs/AGENT_REFERENCE.md) before changing evaluation, packaging, review, or release behavior.
