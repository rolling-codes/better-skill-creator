#!/usr/bin/env bash
# Run every check this skill has: structural validation, linting, static
# analysis, then the live trigger-test suite.
#
# Usage: scripts/validate_all.sh [path/to/skill-folder]
#
# The offline checks live in this toolkit (the directory that contains the
# scripts package). They are run from there and pointed at the skill path, so
# the same script can validate skill-creator and any other skill folder.
# skill_test.py shells out to a live `claude -p` subprocess per query, so it
# is slow and needs Claude Code; that is why the pre-commit hook runs only the
# offline checks and this script is what you run before a release.
#
# review_gate runs with --release for the toolkit, and for any other skill that
# already has review.yaml, so a recorded activation skip cannot clear this
# script. A skill with no review record (including examples/release-notes) stays
# on the development gate.
set -uo pipefail

SKILL_PATH="$(cd "${1:-.}" && pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLKIT="$(cd "$SCRIPT_DIR/.." && pwd)"

PY=""
for candidate in python3 python; do
    # A command's presence is insufficient: reject non-running Store aliases,
    # unsupported Python versions, and installations missing PyYAML.
    # Accept startup banners; emit the final marker without Windows CRLF.
    if probe="$("$candidate" -c 'import sys
if sys.version_info < (3, 12):
    raise SystemExit(1)
import yaml
sys.stdout.write("bsc-python-ready")' 2>/dev/null)" &&
            [ "${probe##*$'\n'}" = "bsc-python-ready" ]; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "no working Python 3.12+ with PyYAML found (tried python3 and python)" >&2
    exit 1
fi

fail=0

run_module() {
    local label="$1"; shift
    echo "== ${label} =="
    ( cd "$TOOLKIT" && "$PY" -m "$@" "$SKILL_PATH" )
    local rc=$?
    # 0 = clean, 2 = warnings/notes only. Anything else is a real failure.
    if [ $rc -ne 0 ] && [ $rc -ne 2 ]; then
        fail=1
    fi
    echo
}

run_module "quick_validate.py" scripts.quick_validate
run_module "lint.py"           scripts.lint
run_module "static_analysis.py" scripts.static_analysis
# Toolkit pre-release, or a skill that already recorded a review/skip.
release_args=()
if [ "$(cd "$SKILL_PATH" && pwd -P)" = "$(cd "$TOOLKIT" && pwd -P)" ] || [ -f "$SKILL_PATH/review.yaml" ]; then
    release_args=(--release)
fi
run_module "review_gate.py"    scripts.review_gate "${release_args[@]}"

# Repo-level checks CI also enforces (pyright is not among them: run it separately).
# They validate the toolkit itself, so they run once, when the toolkit is the target.
# Paths are compared physically so a symlinked or differently spelled path still matches.
if [ "$(cd "$SKILL_PATH" && pwd -P)" = "$(cd "$TOOLKIT" && pwd -P)" ]; then
    # CI treats any source_rules finding as a failure (only exit 0 passes).
    echo "== source_rules =="
    ( cd "$TOOLKIT" && "$PY" -m scripts.source_rules . ) || fail=1
    echo
    # CI tolerates warnings-only (exit 2) for doc_sync and claims_check.
    for mod in scripts.doc_sync scripts.claims_check; do
        echo "== ${mod#scripts.} =="
        ( cd "$TOOLKIT" && "$PY" -m "$mod" )
        rc=$?
        if [ $rc -ne 0 ] && [ $rc -ne 2 ]; then fail=1; fi
        echo
    done
else
    echo "SKIPPED: source_rules, doc_sync and claims_check only run when the target is the toolkit itself ($TOOLKIT); the target was $SKILL_PATH."
    echo
fi

echo "== skill_test.py =="
if command -v claude >/dev/null 2>&1; then
    # Run as a module from the toolkit. Invoking the file by path puts scripts/
    # on sys.path and used to shadow the stdlib types module.
    ( cd "$TOOLKIT" && "$PY" -m scripts.skill_test "$SKILL_PATH" ) || fail=1
else
    echo "SKIPPED: the \`claude\` CLI is not on PATH, so trigger tests cannot run."
fi

exit $fail
