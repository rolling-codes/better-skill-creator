"""Run local, offline adversarial regression suites by attack surface.

This command tests this checkout; it never targets remote services or calls models.
An unavailable suite is an error, never a successful security result.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
import os
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "skills" / "skill-creator" / "tests"
sys.path.insert(0, str(TESTS.parent))
from scripts.claude_process import run_process

VECTORS = {
    "filesystem": ["test_path_containment.py", "test_filesystem_audit.py"],
    "process": ["test_claude_runtime_contract.py", "test_process_audit.py"],
    "evaluation": ["test_blind_judging.py", "test_run_eval_stream.py", "test_run_eval_provenance.py",
                   "test_transcript_evidence_integrity.py", "test_final_holdout_integrity.py"],
    "review": ["test_review_gate_verdict.py", "test_review_regressions.py", "test_review_evidence_capture.py"],
    "source": ["test_source_rules.py", "test_hardening.py"],
    "viewer": ["test_generate_review.py", "test_eval_viewer_feedback.py", "test_viewer_audit.py"],
    "reporting": ["test_original_reporting.py", "test_aggregate_benchmark.py"],
    "portability": ["test_shell_python.py", "test_bsc_hooks.py", "test_filesystem_audit.py"],
    "improvement": ["test_improve_skill.py", "test_learn_from_skill.py", "test_improvement_study.py",
                    "test_study_receipts.py", "test_improvement_study_report_fixes.py",
                    "test_study_execution_fixes.py", "test_study_audit_fixes.py",
                    "test_study_bot_regressions.py"],
}


def execution_counts(path: Path) -> dict[str, int]:
    """Count actual JUnit cases, rather than trusting a successful process exit."""
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("JUnit evidence exceeds 16 MiB")
    root = ET.fromstring(path.read_bytes())
    if root.tag not in {"testsuites", "testsuite"}:
        raise ValueError("invalid JUnit evidence root")
    counts = dict(passed=0, failed=0, errors=0, skipped=0)
    for case in root.iter("testcase"):
        key = ("errors" if case.find("error") is not None else
               "failed" if case.find("failure") is not None else
               "skipped" if case.find("skipped") is not None else "passed")
        counts[key] += 1
    return counts


def audit(vectors: list[str], timeout: int = 600) -> dict:
    if type(timeout) is not int or timeout < 1:
        raise ValueError("timeout must be a positive integer")
    if not vectors or any(name not in VECTORS for name in vectors):
        raise ValueError("select at least one known vector")
    results = []
    for name in dict.fromkeys(vectors):
        files = [TESTS / filename for filename in VECTORS[name]]
        missing = [str(path.relative_to(ROOT)) for path in files if not path.is_file()]
        if missing:
            results.append({"vector": name, "status": "error", "missing": missing})
            continue
        with tempfile.TemporaryDirectory(prefix="bsc-audit-") as temp:
            junit = Path(temp) / "pytest.xml"
            env = dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp,
                       PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                       PYTHONPATH=os.pathsep.join((str(TESTS.parent), str(ROOT))))
            for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_CURRENT_TEST"):
                env.pop(key, None)
            command = [sys.executable, "-m", "pytest", "-q", "-o", "addopts=",
                       "--junitxml", str(junit),
                       "--basetemp", str(Path(temp) / "pytest"), *map(str, files)]
            proc = run_process(command, "", cwd=ROOT, env=env, timeout=timeout)
            status = ("timeout" if proc.timed_out else "error" if proc.transport_error
                      else "passed" if proc.returncode == 0
                      else "failed" if proc.returncode == 1 else "error")
            code = proc.returncode
            counts = None
            evidence_error = ""
            try:
                counts = execution_counts(junit)
                if status == "passed" and (not counts["passed"] or counts["failed"] or counts["errors"]):
                    status = "error"
                    evidence_error = "successful exit without passing execution evidence"
            except (OSError, ValueError, ET.ParseError) as exc:
                if status == "passed":
                    status = "error"
                evidence_error = f"unreadable execution evidence: {type(exc).__name__}"
            output = proc.stdout + proc.stderr
            size = len(output)
            output = output[-16000:]
            results.append({"vector": name, "status": status, "returncode": code,
                            "output_tail": output, "output_truncated": size > 16000,
                            "tests": counts, "evidence_error": evidence_error,
                            "transport_error": proc.transport_error})
    return {"scope": "offline local regression tests; not proof of security",
            "passed": all(row["status"] == "passed" for row in results), "vectors": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vector", action="append", choices=sorted(VECTORS))
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    report = audit(args.vector or list(VECTORS), args.timeout)
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
