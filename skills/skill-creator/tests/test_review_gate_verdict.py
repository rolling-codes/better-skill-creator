"""Regression tests for completion-adversary verdict enforcement in the review gate.

G5 gap: the gate previously passed when completion_gate_status='passed' but
the completion-adversary report contained verdict='incomplete'.  These tests
confirm the fix and guard its intended behaviour.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
REPO = SKILL.parent.parent
sys.path.insert(0, str(SKILL))

from scripts.review import ReviewRecord, REQUIRED_ROLES, COMPLETION_ROLE
from scripts.review_gate import analyze
from scripts import review_gate
from scripts.skill_ir import Skill


@pytest.mark.parametrize("release,expected_code,summary", [
    (False, 0, "Review gate: skipped — no review record"),
    (True, 1, "Review gate: failed — 1 error(s)"),
])
def test_skipped_review_cli_summary(tmp_path, monkeypatch, capsys, release, expected_code, summary):
    root = tmp_path / "minimal"
    shutil.copytree(REPO / "examples/release-notes", root)
    monkeypatch.setattr(sys, "argv", ["review_gate", str(root)] + (["--release"] if release else []))
    assert review_gate._main() == expected_code
    assert capsys.readouterr().out.strip().splitlines()[-1] == summary


# ---------------------------------------------------------------------------
# Unit tests: ReviewRecord.completion_adversary_verdict()
# ---------------------------------------------------------------------------

def test_verdict_complete_from_report():
    rec = ReviewRecord(completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"})
    assert rec.completion_adversary_verdict() == "complete"


def test_verdict_incomplete_from_report():
    rec = ReviewRecord(completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "incomplete"})
    assert rec.completion_adversary_verdict() == "incomplete"


def test_verdict_uppercase_normalized():
    rec = ReviewRecord(completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "COMPLETE"})
    assert rec.completion_adversary_verdict() == "complete"


def test_verdict_missing_field_returns_empty():
    rec = ReviewRecord(completion_adversary_report={"role": COMPLETION_ROLE})
    assert rec.completion_adversary_verdict() == ""


def test_verdict_from_adversarial_findings_fallback():
    rec = ReviewRecord(adversarial_findings=[{"role": COMPLETION_ROLE, "verdict": "incomplete"}])
    assert rec.completion_adversary_verdict() == "incomplete"


def test_verdict_report_takes_priority_over_findings():
    rec = ReviewRecord(
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        adversarial_findings=[{"role": COMPLETION_ROLE, "verdict": "incomplete"}],
    )
    assert rec.completion_adversary_verdict() == "complete"


def test_verdict_empty_report_falls_through_to_findings():
    rec = ReviewRecord(
        completion_adversary_report={"role": COMPLETION_ROLE},
        adversarial_findings=[{"role": COMPLETION_ROLE, "verdict": "incomplete"}],
    )
    assert rec.completion_adversary_verdict() == "incomplete"


def test_verdict_no_adversary_data_returns_empty():
    rec = ReviewRecord()
    assert rec.completion_adversary_verdict() == ""


# ---------------------------------------------------------------------------
# Integration tests: analyze() verdict enforcement
# ---------------------------------------------------------------------------

def _required_findings(roles=REQUIRED_ROLES):
    return [{"role": r, "findings": []} for r in roles]


@pytest.fixture
def minimal_skill(tmp_path):
    """Minimal skill directory with required agent stubs for gate testing."""
    root = tmp_path / "test-skill"
    shutil.copytree(REPO / "examples/release-notes", root)
    # Add required agent stubs so the gate doesn't fail on missing-agent checks
    agents = root / "agents"
    agents.mkdir(exist_ok=True)
    for name in ("outcome-analyst", "scope-adversary", "architecture-reviewer",
                 "completion-adversary"):
        (agents / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
    return root


def _write_review(skill_dir, verdict, gate_status="passed"):
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(skill_dir),
        activation_required=True,
        activation_reason="test",
        independent_findings=_required_findings(),
        consolidated_decision={"accepted": "test"},
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": verdict},
        completion_gate_status=gate_status,
    )
    rec.write(skill_dir)


def _error_rules(skill_dir):
    return {f.rule for f in analyze(Skill.from_path(skill_dir)) if f.severity == "error"}


def test_gate_errors_on_incomplete_verdict_with_passed_status(minimal_skill):
    """Dangerous mismatch: adversary says incomplete, gate says passed."""
    _write_review(minimal_skill, verdict="incomplete", gate_status="passed")
    assert "review-adversary-verdict" in _error_rules(minimal_skill)


def test_gate_passes_on_complete_verdict_with_passed_status(minimal_skill):
    """Valid state: adversary confirms complete, gate is passed."""
    _write_review(minimal_skill, verdict="complete", gate_status="passed")
    assert "review-adversary-verdict" not in _error_rules(minimal_skill)


def test_gate_errors_on_missing_verdict_with_passed_status(minimal_skill):
    """Adversary report present but verdict field absent."""
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="test",
        independent_findings=_required_findings(),
        consolidated_decision={"accepted": "test"},
        completion_adversary_report={"role": COMPLETION_ROLE},  # no verdict key
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-adversary-verdict" in _error_rules(minimal_skill)


def test_gate_no_verdict_error_when_status_is_failed(minimal_skill):
    """When gate_status is failed, the verdict check should not fire."""
    _write_review(minimal_skill, verdict="incomplete", gate_status="failed")
    rules = _error_rules(minimal_skill)
    assert "review-adversary-verdict" not in rules
    # Gate still fails for the right reason
    assert "review-gate-not-passed" in rules


def test_gate_no_verdict_error_without_adversary_report(minimal_skill):
    """Missing adversary report triggers missing-adversary, not verdict error."""
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="test",
        independent_findings=_required_findings(),
        consolidated_decision={"accepted": "test"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    rules = _error_rules(minimal_skill)
    assert "review-missing-completion-adversary" in rules
    assert "review-adversary-verdict" not in rules


def test_gate_uppercase_verdict_passes(minimal_skill):
    """Verdict normalised to lowercase; COMPLETE must not trigger the error."""
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="test",
        independent_findings=_required_findings(),
        consolidated_decision={"accepted": "test"},
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "COMPLETE"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-adversary-verdict" not in _error_rules(minimal_skill)


@pytest.mark.parametrize("report", [
    {"role": COMPLETION_ROLE, "verdict": None},
    {"role": "scope-reviewer", "verdict": "incomplete"},
    {"verdict": "incomplete"},
])
def test_unusable_report_verdict_falls_back(report):
    rec = ReviewRecord(
        completion_adversary_report=report,
        adversarial_findings=[{"role": COMPLETION_ROLE, "verdict": "complete"}],
    )
    assert rec.completion_adversary_verdict() == "complete"
    rec.adversarial_findings = []
    assert rec.completion_adversary_verdict() == ""


@pytest.mark.parametrize("nested", [[], [{"finding": "minor issue", "severity": "low"}],
                                     [{"verdict": "incomplete"}]])
def test_parent_report_verdict_precedes_nested_findings(nested):
    rec = ReviewRecord(adversarial_findings=[
        {"role": "scope-reviewer", "verdict": "incomplete"},
        {"role": COMPLETION_ROLE, "verdict": None},
        {"role": COMPLETION_ROLE, "verdict": " COMPLETE ", "findings": nested},
    ])
    assert rec.completion_adversary_verdict() == "complete"


# ---------------------------------------------------------------------------
# Phase 2: Evidence-Backed Completion Gate (Closing Limit G3)
# ---------------------------------------------------------------------------

def _synthesis():
    return {
        "accepted_findings": [],
        "rejected_findings": [],
        "chosen_interpretation": "test",
    }


def _write_evidence(skill_dir, filename="behavior_evidence.json", **overrides):
    import json
    from scripts.file_policy import behavior_manifest_digest
    manifest_digest = behavior_manifest_digest(skill_dir)

    data = {
        "skill_name": skill_dir.name,
        "provenance": {
            "skill_manifest_sha256": overrides.get("manifest_sha256", manifest_digest),
            "transcript_sha256": overrides.get("transcript_sha256", "a" * 64),
            "transcript_integrity": overrides.get("integrity", {"complete": True, "format": "jsonl", "issues": []}),
        },
        "summary": {
            "passed": overrides.get("passed", 2),
            "failed": overrides.get("failed", 0),
            "undetermined": overrides.get("undetermined", 0),
            "total": overrides.get("total", 2),
            "verdict": overrides.get("verdict", "PASS"),
        },
        "expectations": overrides.get("expectations", [
            {"text": "assertion 1", "verdict": "PASS", "evidence": "found"},
            {"text": "assertion 2", "verdict": "PASS", "evidence": "found"},
        ]),
    }
    target = skill_dir / filename
    target.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return target


def test_gate_passes_with_valid_behavior_evidence(minimal_skill):
    _write_evidence(minimal_skill)
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path="behavior_evidence.json",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert _error_rules(minimal_skill) == set()


@pytest.mark.parametrize("relative", ["/dev/zero", "../outside.json"])
def test_evidence_path_must_stay_inside_the_skill(minimal_skill, relative):
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path=relative,
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-path" in _error_rules(minimal_skill)


def test_gate_errors_when_required_behavior_evidence_missing(minimal_skill):
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        workflow="evaluation",  # Requires behavior_evidence.json
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-missing" in _error_rules(minimal_skill)


def test_gate_errors_when_behavior_evidence_transcript_incomplete(minimal_skill):
    _write_evidence(minimal_skill, integrity={"complete": False, "format": "jsonl", "issues": ["missing tool results"]})
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path="behavior_evidence.json",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-incomplete-transcript" in _error_rules(minimal_skill)


def test_gate_errors_when_behavior_evidence_stale(minimal_skill):
    _write_evidence(minimal_skill, manifest_sha256="b" * 64)  # Mismatched hash
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path="behavior_evidence.json",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-stale" in _error_rules(minimal_skill)


def test_gate_errors_when_behavior_evidence_has_undetermined(minimal_skill):
    _write_evidence(minimal_skill, passed=1, undetermined=1, verdict="UNDETERMINED")
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path="behavior_evidence.json",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-unmet-behavior" in _error_rules(minimal_skill)


def test_gate_errors_when_behavior_evidence_tampered_hash(minimal_skill):
    _write_evidence(minimal_skill, transcript_sha256="invalid-sha")
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="evaluation test",
        behavior_evidence_path="behavior_evidence.json",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert "review-evidence-tampered" in _error_rules(minimal_skill)


def test_gate_ignores_behavior_evidence_when_workflow_does_not_require_it(minimal_skill):
    # No behavior_evidence_path, workflow is docs_only
    from scripts.file_policy import source_manifest
    rec = ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="docs update",
        workflow="docs_only",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    )
    rec.write(minimal_skill)
    assert _error_rules(minimal_skill) == set()


@pytest.mark.parametrize("digest", [None, 42, {}, "", "a" * 63, "a" * 65, "A" * 64, "z" * 64])
def test_gate_rejects_unbound_behavior_evidence(minimal_skill, digest):
    _write_evidence(minimal_skill, manifest_sha256=digest)
    _write_review(minimal_skill, "complete")
    rec = ReviewRecord.from_skill_path(minimal_skill)
    rec.behavior_evidence_path = "behavior_evidence.json"
    rec.write(minimal_skill)
    assert "review-evidence-unbound" in _error_rules(minimal_skill)


def test_gate_rejects_removed_behavior_digest(minimal_skill):
    import json
    evidence = _write_evidence(minimal_skill)
    data = json.loads(evidence.read_text(encoding="utf-8"))
    del data["provenance"]["skill_manifest_sha256"]
    evidence.write_text(json.dumps(data), encoding="utf-8")
    _write_review(minimal_skill, "complete")
    rec = ReviewRecord.from_skill_path(minimal_skill)
    rec.workflow = "evaluation"
    rec.write(minimal_skill)
    assert "review-evidence-unbound" in _error_rules(minimal_skill)


@pytest.mark.parametrize("overrides", [
    {"expectations": [], "total": 0},
    {"expectations": [{"verdict": "FAIL"}, {"verdict": "PASS"}]},
    {"expectations": [{"verdict": "UNDETERMINED"}, {"verdict": "PASS"}]},
    {"expectations": [{}, {"verdict": "PASS"}]},
    {"expectations": [None, {"verdict": "PASS"}]},
    {"total": 3},
])
def test_gate_rejects_inconsistent_behavior_rows(minimal_skill, overrides):
    _write_evidence(minimal_skill, **overrides)
    _write_review(minimal_skill, "complete")
    rec = ReviewRecord.from_skill_path(minimal_skill)
    rec.workflow = "evaluation"
    rec.write(minimal_skill)
    assert "review-evidence-inconsistent" in _error_rules(minimal_skill)


def test_review_null_optional_fields_are_empty(tmp_path):
    path = tmp_path / "review.yaml"
    path.write_text("workflow: null\nbehavior_evidence_path: null\n", encoding="utf-8")
    rec = ReviewRecord.from_yaml(path)
    assert rec.workflow == rec.behavior_evidence_path == ""
    assert "workflow" not in rec.to_dict()
    assert "behavior_evidence_path" not in rec.to_dict()


def test_nested_evidence_digest_matches_gate(minimal_skill):
    (minimal_skill / "evals").mkdir()
    (minimal_skill / "evals/grading.json").write_text("{}", encoding="utf-8")
    _write_evidence(minimal_skill, filename="evals/behavior_evidence.json")
    _write_review(minimal_skill, "complete")
    rec = ReviewRecord.from_skill_path(minimal_skill)
    rec.behavior_evidence_path = "evals/behavior_evidence.json"
    rec.consolidated_decision = _synthesis()
    rec.write(minimal_skill)
    assert _error_rules(minimal_skill) == set()


@pytest.mark.parametrize("has_skip", [False, True])
def test_package_requires_review_even_with_locally_written_pass_evidence(tmp_path, capsys, has_skip):
    from scripts.file_policy import source_manifest
    from scripts.package_skill import package_skill

    root = tmp_path / "release-note-draft"
    shutil.copytree(REPO / "examples/release-notes", root)
    if has_skip:
        _write_evidence(root)
        ReviewRecord(
            source_manifest=source_manifest(root),
            activation_required=False,
            activation_reason="Text-only change.",
        ).write(root)
        assert analyze(Skill.from_path(root)) == []

    dist = tmp_path / "dist"
    assert package_skill(root, dist) is None
    assert not list(dist.glob("*.skill"))
    assert ("review-evidence-unverified" if has_skip else "review-skipped") in capsys.readouterr().out


def test_unwired_review_agents_block_release(minimal_skill):
    from scripts.file_policy import source_manifest

    ReviewRecord(
        source_manifest=source_manifest(minimal_skill),
        activation_required=True,
        activation_reason="Substantial change.",
        independent_findings=_required_findings(),
        consolidated_decision=_synthesis(),
        completion_adversary_report={"role": COMPLETION_ROLE, "verdict": "complete"},
        completion_gate_status="passed",
    ).write(minimal_skill)
    skill = Skill.from_path(minimal_skill)
    assert {(f.severity, f.rule) for f in analyze(skill)} == {("warning", "review-agent-unwired")}
    assert {(f.severity, f.rule) for f in analyze(skill, release=True)} == {("error", "review-agent-unwired")}
