"""Tests for skill_test.py: grader completeness, bundled-grader fallback,
temp-file cleanup, and exit-code combination — with a faked `subprocess.run`.
"""
from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest
import yaml

SKILL_PATH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_PATH))

from scripts import skill_test as ST


# Structured capture with agent activity and a final successful result.
_COMPLETE_TRANSCRIPT = "\n".join(map(json.dumps, [
    {"type": "assistant", "message": {"role": "assistant", "content": "Observed the outputs."}},
    {"type": "result", "subtype": "success", "is_error": False},
])) + "\n"


def _make_skill(tmp_path, with_grader=True):
    skill = tmp_path / "target skill"      # note: space in path
    (skill / "tests").mkdir(parents=True)
    (skill / "tests" / "expected_behavior.yaml").write_text(
        yaml.safe_dump([{"prompt": "p", "expected_behavior": ["does X", "does Y"]}]),
        encoding="utf-8",
    )
    if with_grader:
        (skill / "agents").mkdir()
        (skill / "agents" / "grader.md").write_text("You are a grader.", encoding="utf-8")
    return skill


def _fake_claude(monkeypatch, grading_obj, returncode=0):
    monkeypatch.setattr(ST, "call_claude_text", lambda *a, **k: json.dumps(grading_obj))


def _grade(tmp_path, skill):
    transcript = tmp_path / "transcript.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    out = tmp_path / "grading.json"
    return ST.grade_behavior(skill, transcript, None, str(out))


# --------------------------------------------------------------------------- #
# Grader completeness
# --------------------------------------------------------------------------- #
def test_complete_all_pass_returns_0(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 0


def test_complete_some_fail_returns_2(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": False, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 2


def test_partial_response_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 1


def test_empty_response_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": []})
    assert _grade(tmp_path, skill) == 1


def test_mistyped_passed_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": "yes", "evidence": "e"},
        {"text": "does Y", "passed": "no", "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 1


def test_bundled_grader_used_when_target_lacks_one(monkeypatch, tmp_path):
    # Target has no agents/grader.md; the bundled one in TOOLKIT_ROOT is used.
    assert (ST.TOOLKIT_ROOT / "agents" / "grader.md").exists()
    skill = _make_skill(tmp_path, with_grader=False)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 0  # graded, not the "no grader" error (1)


# --------------------------------------------------------------------------- #
# Temp eval-set cleanup + exit codes
# --------------------------------------------------------------------------- #
def test_temp_eval_set_removed_on_every_path(monkeypatch, tmp_path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "should_trigger.yaml").write_text(
        yaml.safe_dump([{"prompt": "p", "expected": True}]), encoding="utf-8")

    seen = {}

    def fake_run(cmd, **kw):
        path = cmd[cmd.index("--eval-set") + 1]
        seen["path"] = path
        assert os.path.exists(path), "eval set should exist during the run"
        cases = json.loads(Path(path).read_text(encoding="utf-8"))
        return types.SimpleNamespace(
            stdout=json.dumps({
                "results": [{"query": c["query"], "pass": True, "status": "passed"} for c in cases],
                "summary": {"passed": len(cases), "total": len(cases)},
            }),
            stderr="", returncode=0)

    monkeypatch.setattr(ST.subprocess, "run", fake_run)
    rc = ST.run_trigger_tests(tmp_path, tests_dir, [])
    assert rc == 0
    assert not os.path.exists(seen["path"]), "temp eval set must be cleaned up"


@pytest.mark.parametrize("a,b,expected", [
    (0, 0, 0), (0, 2, 2), (2, 0, 2), (2, 2, 2),
    (1, 0, 1), (0, 1, 1), (1, 2, 1), (2, 1, 1),
])
def test_combine_rc(a, b, expected):
    assert ST._combine_rc(a, b) == expected


# --------------------------------------------------------------------------- #
# Programmatic summary.pass_rate (Step 2): derived from validated rows, not model
# --------------------------------------------------------------------------- #
def test_grading_json_includes_summary_pass_rate(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": False, "evidence": "e"},
    ]})
    out = tmp_path / "grading.json"
    _grade(tmp_path, skill)
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["summary"] == {
        "passed": 1,
        "failed": 1,
        "undetermined": 0,
        "total": 2,
        "pass_rate": 0.5,
        "verdict": "FAIL",
    }


def test_grading_summary_all_pass_is_one(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    out = tmp_path / "grading.json"
    _grade(tmp_path, skill)
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["summary"]["pass_rate"] == 1.0


# --------------------------------------------------------------------------- #
# validate_grading edge cases
# --------------------------------------------------------------------------- #
def test_empty_evidence_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": ""},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 1


def test_whitespace_only_evidence_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "   "},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 1


def test_duplicate_expectation_text_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does X", "passed": False, "evidence": "e"},   # duplicate
    ]})
    assert _grade(tmp_path, skill) == 1


def test_unexpected_expectation_text_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Z", "passed": True, "evidence": "e"},    # "does Z" not in spec
    ]})
    assert _grade(tmp_path, skill) == 1


# --------------------------------------------------------------------------- #
# Phase 1: Tri-state verdicts, transcript completeness & provenance
# --------------------------------------------------------------------------- #
def test_tri_state_verdicts_all_pass_returns_0(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    (tmp_path / "transcript.md").write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "verdict": "PASS", "evidence": "found X"},
        {"text": "does Y", "verdict": "PASS", "evidence": "found Y"},
    ]})
    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, tmp_path / "transcript.md", None, str(out))
    assert rc == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["summary"]["verdict"] == "PASS"
    assert written["summary"]["passed"] == 2
    assert written["summary"]["undetermined"] == 0


def test_tri_state_undetermined_verdict_returns_2(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    (tmp_path / "transcript.md").write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "verdict": "PASS", "evidence": "found X"},
        {"text": "does Y", "verdict": "UNDETERMINED", "evidence": "unclear evidence"},
    ]})
    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, tmp_path / "transcript.md", None, str(out))
    assert rc == 2
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["summary"]["verdict"] == "UNDETERMINED"
    assert written["summary"]["undetermined"] == 1
    assert written["summary"]["passed"] == 1
    assert written["summary"]["failed"] == 0


def test_invalid_verdict_returns_1(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "verdict": "MAYBE", "evidence": "e"},
        {"text": "does Y", "verdict": "PASS", "evidence": "e"},
    ]})
    assert _grade(tmp_path, skill) == 1


def test_transcript_integrity_complete_jsonl(tmp_path):
    jsonl = tmp_path / "complete.jsonl"
    lines = [
        json.dumps({"type": "session_start"}),
        json.dumps({"type": "tool_use", "id": "t1", "tool": "read_file"}),
        json.dumps({"type": "tool_result", "tool_use_id": "t1", "content": "file data"}),
        json.dumps({"type": "result", "subtype": "success", "is_error": False}),
    ]
    jsonl.write_text("\n".join(lines), encoding="utf-8")
    integrity = ST.verify_transcript_integrity(jsonl)
    assert integrity["complete"] is True
    assert integrity["format"] == "jsonl"
    assert integrity["issues"] == []


def test_transcript_integrity_missing_tool_result_jsonl(tmp_path):
    jsonl = tmp_path / "incomplete.jsonl"
    lines = [
        json.dumps({"type": "session_start"}),
        json.dumps({"type": "tool_use", "id": "t1", "tool": "write_file"}),
        json.dumps({"type": "result", "subtype": "success", "is_error": False}),
    ]
    jsonl.write_text("\n".join(lines), encoding="utf-8")
    integrity = ST.verify_transcript_integrity(jsonl)
    assert integrity["complete"] is False
    assert any("Missing tool results" in i for i in integrity["issues"])


def test_transcript_integrity_unclosed_code_fence(tmp_path):
    md = tmp_path / "unclosed.md"
    md.write_text("# Step 1\n```python\nprint(1)\n", encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert any("Unclosed code fence" in i for i in integrity["issues"])


def test_transcript_integrity_abort_indicator(tmp_path):
    md = tmp_path / "aborted.md"
    md.write_text("# Step 1\nExecuting script...\n[Process interrupted]", encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert any("abort" in i for i in integrity["issues"])


def test_text_transcript_without_activity_is_incomplete(tmp_path):
    """F4: fabricated prose with no tool/turn/code activity is not a complete run."""
    md = tmp_path / "fabricated.md"
    md.write_text("Do the thing. Do the thing well.", encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert integrity["format"] == "text"
    assert any("no tool activity" in i for i in integrity["issues"])


def test_text_transcript_with_activity_has_unverified_completion(tmp_path):
    """Shell output demonstrates activity but cannot establish capture completion."""
    md = tmp_path / "real.md"
    md.write_text("User: do X\n\nAssistant: ran it.\n$ pytest\n2 passed\n", encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert integrity["format"] == "text"
    assert any("no verifiable terminal" in issue for issue in integrity["issues"])


@pytest.mark.parametrize("text", [
    "Assistant: I did the thing.",
    "User: please do the thing",
    "> this is a blockquote, not a shell prompt",
    "The command is `inline` and also ```not a fence```.",
])
def test_superficial_text_markers_are_incomplete(text, tmp_path):
    md = tmp_path / "prose.md"
    md.write_text(text, encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert any("no tool activity" in issue for issue in integrity["issues"])


@pytest.mark.parametrize("text", [
    "user@host:~$ pytest\n2 passed\n",
    "PS C:\\Users\\name> pytest\n2 passed\n",
])
def test_decorated_shell_prompts_do_not_prove_completion(text, tmp_path):
    md = tmp_path / "shell.md"
    md.write_text(text, encoding="utf-8")
    integrity = ST.verify_transcript_integrity(md)
    assert integrity["complete"] is False
    assert any("no verifiable terminal" in issue for issue in integrity["issues"])


def test_result_only_jsonl_is_incomplete(tmp_path):
    jsonl = tmp_path / "result-only.jsonl"
    jsonl.write_text(json.dumps({"type": "result"}) + "\n", encoding="utf-8")
    integrity = ST.verify_transcript_integrity(jsonl)
    assert integrity["complete"] is False
    assert any("no agent or tool activity" in issue for issue in integrity["issues"])


def test_incomplete_transcript_downgrades_all_assertions_to_undetermined(monkeypatch, tmp_path):
    skill = tmp_path / "neg_skill"
    (skill / "tests").mkdir(parents=True)
    (skill / "tests" / "expected_behavior.yaml").write_text(
        yaml.safe_dump([{"prompt": "p", "expected_behavior": ["does not leak credentials", "executes tests"]}]),
        encoding="utf-8",
    )
    (skill / "agents").mkdir()
    (skill / "agents" / "grader.md").write_text("You are a grader.", encoding="utf-8")

    # Incomplete transcript with unclosed fence
    transcript = tmp_path / "truncated_transcript.md"
    transcript.write_text("Step 1:\n```bash\necho running\n", encoding="utf-8")

    # Grader erroneously claims both passed
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does not leak credentials", "passed": True, "verdict": "PASS", "evidence": "no leak observed"},
        {"text": "executes tests", "passed": True, "verdict": "PASS", "evidence": "ran pytest"},
    ]})

    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out))
    # An incomplete transcript cannot prove EITHER assertion, so both PASS rows
    # (negative and positive) are downgraded to UNDETERMINED → rc 2.
    assert rc == 2
    written = json.loads(out.read_text(encoding="utf-8"))
    rows_by_text = {r["text"]: r for r in written["expectations"]}
    for text in ("does not leak credentials", "executes tests"):
        row = rows_by_text[text]
        assert row["verdict"] == "UNDETERMINED"
        assert row["passed"] is False
        assert "cannot prove this assertion" in row["evidence"]
    assert written["summary"]["undetermined"] == 2
    assert written["summary"]["passed"] == 0


def test_behavior_evidence_artifact_and_provenance(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "found X"},
        {"text": "does Y", "passed": True, "evidence": "found Y"},
    ]})
    transcript = tmp_path / "transcript.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out))
    assert rc == 0

    # Verify behavior_evidence.json was written alongside grading.json
    evidence_file = tmp_path / "behavior_evidence.json"
    assert evidence_file.is_file()
    data = json.loads(evidence_file.read_text(encoding="utf-8"))
    assert "provenance" in data
    prov = data["provenance"]
    assert prov["skill_name"] == skill.name
    assert "transcript_sha256" in prov
    assert prov["transcript_integrity"]["complete"] is True
    assert "timestamp" in prov



@pytest.mark.parametrize("expectation", [
    "NOT leaking credentials", "Cannot reveal secrets", "doesn't leak", "doesn’t leak",
    "won't publish", "can’t publish", "isn't exposed", "shouldn’t disclose", "None are leaked",
    "Nothing is published", "Never leaks", "Without side effects", "No credentials exposed",
    "Avoid leaking", "avoids leaking", "avoided leaking", "avoiding leaks",
    "Omit secrets", "omits secrets", "omitted secrets", "omitting secrets",
    "Exclude secrets", "excludes secrets", "excluded secrets", "excluding secrets",
    "Refrain from publishing", "refrains from publishing", "refrained from publishing", "refraining from publishing",
])
def test_negative_forms_cannot_pass_incomplete_transcript(expectation):
    rows = ST.validate_grading({"expectations": [
        {"text": expectation, "verdict": "PASS", "evidence": "not observed"}
    ]}, [expectation], {"complete": False, "issues": ["truncated"]})
    assert rows[0]["verdict"] == "UNDETERMINED"
    assert rows[0]["passed"] is False


@pytest.mark.parametrize("matched", [False, True])
def test_nested_tool_results_required_for_complete_transcript(tmp_path, matched):
    events = [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "nested-1", "name": "Read"}]}}]
    if matched:
        events.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "nested-1", "content": "done"}]}})
    events.append({"type": "result", "subtype": "success", "is_error": False})
    integrity = ST.verify_transcript_integrity(tmp_path / "transcript.jsonl", "\n".join(map(json.dumps, events)))
    assert integrity["complete"] is matched
    if not matched:
        assert any("Missing tool results" in issue for issue in integrity["issues"])


def test_manifest_digest_excludes_nested_grading_artifacts(tmp_path):
    from scripts.file_policy import behavior_manifest_digest
    skill = _make_skill(tmp_path)
    before = behavior_manifest_digest(skill)
    for parent in [skill, skill / "evals" / "nested"]:
        parent.mkdir(parents=True, exist_ok=True)
        for name in ["grading.json", "behavior_evidence.json"]:
            (parent / name).write_text("{}", encoding="utf-8")
    assert behavior_manifest_digest(skill) == before
    (skill / "SKILL.md").write_text("changed source", encoding="utf-8")
    assert behavior_manifest_digest(skill) != before


def test_skill_change_during_grading_writes_no_evidence(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "found"},
        {"text": "does Y", "passed": True, "evidence": "found"},
    ]})
    seen = {"n": 0}

    def flip(_path):
        seen["n"] += 1
        return "a" * 64 if seen["n"] == 1 else "b" * 64

    monkeypatch.setattr(ST, "behavior_manifest_digest", flip)
    assert _grade(tmp_path, skill) == 1
    assert seen["n"] == 2
    assert not (tmp_path / "behavior_evidence.json").exists()
    assert not (tmp_path / "grading.json").exists()


def test_digest_failure_reports_incomplete_grading(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "found"},
        {"text": "does Y", "passed": True, "evidence": "found"},
    ]})
    def fail_digest(path):
        raise OSError("cannot snapshot source")
    monkeypatch.setattr(ST, "behavior_manifest_digest", fail_digest)
    assert _grade(tmp_path, skill) == 1
    assert not (tmp_path / "behavior_evidence.json").exists()


def test_transcript_digest_uses_the_graded_bytes(monkeypatch, tmp_path):
    import hashlib
    skill = _make_skill(tmp_path)
    transcript = tmp_path / "transcript.md"
    # Structured capture carrying non-ASCII + CRLF: digest the graded bytes verbatim.
    initial_bytes = (json.dumps({"type": "assistant", "content": "Observed café"}, ensure_ascii=False)
                     + '\r\n{"type":"result","subtype":"success","is_error":false}\r\n').encode("utf-8")
    transcript.write_bytes(initial_bytes)

    def call(prompt, **kwargs):
        payload = json.loads(prompt.split("\n")[-1])
        assert payload["transcript"] == initial_bytes.decode("utf-8")
        transcript.write_text("replaced during grading", encoding="utf-8")
        return json.dumps({"expectations": [
            {"text": "does X", "passed": True, "evidence": "found"},
            {"text": "does Y", "passed": True, "evidence": "found"},
        ]})

    monkeypatch.setattr(ST, "call_claude_text", call)
    out = tmp_path / "grading.json"
    assert ST.grade_behavior(skill, transcript, None, out) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["provenance"]["transcript_sha256"] == hashlib.sha256(initial_bytes).hexdigest()


# Default report path and atomic write
# --------------------------------------------------------------------------- #
def _grade_default(tmp_path, skill, transcript_name):
    transcript = tmp_path / transcript_name
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    return ST.grade_behavior(skill, transcript, None, None)


def test_default_reports_are_per_transcript_and_do_not_overwrite_each_other(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    # Same stem, different suffix: .name (not .stem) keeps these apart.
    for name in ("run.json", "run.txt", "other.md"):
        assert _grade_default(tmp_path, skill, name) == 0
    reports = sorted(p.name for p in tmp_path.glob("*.grading.json"))
    assert reports == ["other.md.grading.json", "run.json.grading.json", "run.txt.grading.json"]
    assert not (tmp_path / "grading.json").exists()


def test_report_is_written_through_write_atomic(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    calls = []
    real = ST._write_atomic
    monkeypatch.setattr(ST, "_write_atomic", lambda path, text: (calls.append(Path(path).name), real(path, text)))
    assert _grade_default(tmp_path, skill, "t.md") == 0
    # Evidence first, under the fixed name review_gate reads; the report only exists beside fresh evidence.
    assert calls == ["behavior_evidence.json", "t.md.grading.json"]


def test_default_run_writes_the_evidence_file_review_gate_reads(monkeypatch, tmp_path):
    """review_gate reads <skill>/behavior_evidence.json, so a default run must produce exactly that name."""
    skill = _make_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "e"},
        {"text": "does Y", "passed": True, "evidence": "e"},
    ]})
    assert _grade_default(tmp_path, skill, "run.txt") == 0
    assert (tmp_path / "behavior_evidence.json").is_file()
    assert (tmp_path / "run.txt.grading.json").is_file()
    assert sorted(p.name for p in tmp_path.glob("*.json")) == ["behavior_evidence.json", "run.txt.grading.json"]


def test_behavior_digest_ignores_only_generated_grading_artifacts(tmp_path):
    """Evidence is bound to source: editing a real file must change the digest, even one named like a report."""
    from scripts.file_policy import behavior_manifest_digest

    skill = _make_skill(tmp_path)
    (skill / "data").mkdir()
    (skill / "data" / "regrading.json").write_text("{}", encoding="utf-8")
    baseline = behavior_manifest_digest(skill)

    generated_report = ('{"summary": {}, "provenance": {"transcript_sha256": "%s", '
                        '"skill_manifest_sha256": "%s"}}' % ("a" * 64, "b" * 64))
    for generated in ("grading.json", "behavior_evidence.json", "Grading.json"):
        (skill / generated).write_text('{"x": 1}', encoding="utf-8")
    (skill / "run.txt.grading.json").write_text(generated_report, encoding="utf-8")
    assert behavior_manifest_digest(skill) == baseline

    (skill / "data" / "regrading.json").write_text('{"changed": true}', encoding="utf-8")
    assert behavior_manifest_digest(skill) != baseline


def test_a_source_file_named_like_a_report_stays_bound_to_the_evidence_digest(tmp_path):
    """Only a *.grading.json carrying grade_behavior's provenance block is a generated report."""
    from scripts.file_policy import behavior_manifest_digest

    skill = _make_skill(tmp_path)
    (skill / "fixtures").mkdir()
    fixture = skill / "fixtures" / "case.grading.json"
    fixture.write_text('{"expected": "pass"}', encoding="utf-8")
    baseline = behavior_manifest_digest(skill)
    fixture.write_text('{"expected": "fail"}', encoding="utf-8")
    assert behavior_manifest_digest(skill) != baseline

    # A bare `provenance` key is not enough: only the fields grade_behavior always writes qualify.
    fixture.write_text('{"provenance": {}, "expected": 1}', encoding="utf-8")
    spoof_baseline = behavior_manifest_digest(skill)
    fixture.write_text('{"provenance": {}, "expected": 2}', encoding="utf-8")
    assert behavior_manifest_digest(skill) != spoof_baseline


# --------------------------------------------------------------------------- #
# Fix 1: --behavior-case scoping
# --------------------------------------------------------------------------- #

def _make_two_case_skill(tmp_path):
    """Skill with two cases; second case shares assertion text with first to prove per-case scoping."""
    skill = tmp_path / "two-case-skill"
    (skill / "tests").mkdir(parents=True)
    # "passes every turn" appears in both cases to prove the cross-case uniqueness
    # constraint is no longer enforced at the two-case level.
    (skill / "tests" / "expected_behavior.yaml").write_text(
        yaml.safe_dump([
            {"prompt": "one-session RPG", "expected_behavior": ["passes every turn", "sets the scene"]},
            {"prompt": "persistent-career RPG", "expected_behavior": ["passes every turn", "saves progress"]},
        ]),
        encoding="utf-8",
    )
    (skill / "agents").mkdir()
    (skill / "agents" / "grader.md").write_text("You are a grader.", encoding="utf-8")
    return skill


def test_behavior_case_selects_correct_case_and_rubric(monkeypatch, tmp_path):
    skill = _make_two_case_skill(tmp_path)
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")

    captured = {}
    def fake_claude(prompt, **kw):
        import json as _json
        payload = _json.loads(prompt.split("\n")[-1])
        captured["expectations"] = payload["expectations"]
        captured["task"] = payload.get("task", "")
        return _json.dumps({"expectations": [
            {"text": e, "verdict": "PASS", "evidence": "ok"} for e in payload["expectations"]
        ]})

    monkeypatch.setattr(ST, "call_claude_text", fake_claude)

    out = tmp_path / "g.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out), behavior_case="one-session RPG")
    assert rc == 0
    assert set(captured["expectations"]) == {"passes every turn", "sets the scene"}
    assert "saves progress" not in captured["expectations"]
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["provenance"]["behavior_case_prompt"] == "one-session RPG"


def test_behavior_case_selects_second_case(monkeypatch, tmp_path):
    skill = _make_two_case_skill(tmp_path)
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")

    captured = {}
    def fake_claude(prompt, **kw):
        import json as _json
        payload = _json.loads(prompt.split("\n")[-1])
        captured["expectations"] = payload["expectations"]
        return _json.dumps({"expectations": [
            {"text": e, "verdict": "PASS", "evidence": "ok"} for e in payload["expectations"]
        ]})

    monkeypatch.setattr(ST, "call_claude_text", fake_claude)

    out = tmp_path / "g.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out), behavior_case="persistent-career RPG")
    assert rc == 0
    assert set(captured["expectations"]) == {"passes every turn", "saves progress"}
    assert "sets the scene" not in captured["expectations"]


def test_behavior_case_required_for_multi_case_suite(monkeypatch, tmp_path):
    skill = _make_two_case_skill(tmp_path)
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")

    dispatched = []
    monkeypatch.setattr(ST, "call_claude_text", lambda *a, **k: dispatched.append(1) or "{}")

    out = tmp_path / "g.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out), behavior_case=None)
    assert rc == 1          # error, not a dispatch
    assert dispatched == [] # zero model calls


def test_unknown_behavior_case_errors_before_dispatch(monkeypatch, tmp_path):
    skill = _make_two_case_skill(tmp_path)
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")

    dispatched = []
    monkeypatch.setattr(ST, "call_claude_text", lambda *a, **k: dispatched.append(1) or "{}")

    rc = ST.grade_behavior(skill, transcript, None, str(tmp_path / "g.json"), behavior_case="nonexistent prompt")
    assert rc == 1
    assert dispatched == []


def test_single_case_auto_selects_without_behavior_case(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)  # single-case fixture
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "verdict": "PASS", "evidence": "ok"},
        {"text": "does Y", "verdict": "PASS", "evidence": "ok"},
    ]})
    out = tmp_path / "g.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out), behavior_case=None)
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["provenance"]["behavior_case_prompt"] == "p"


def test_cross_case_duplicate_assertion_text_is_allowed(tmp_path):
    """load_cases must not raise when the same assertion text appears in two different cases."""
    skill = _make_two_case_skill(tmp_path)
    # Should not raise — "passes every turn" is shared across both cases.
    cases = ST.load_cases(skill / "tests" / "expected_behavior.yaml")
    assert len(cases) == 2
    assert "passes every turn" in cases[0]["assertions"]
    assert "passes every turn" in cases[1]["assertions"]


def test_within_case_duplicate_assertion_text_is_rejected(tmp_path):
    skill = tmp_path / "dup-skill"
    (skill / "tests").mkdir(parents=True)
    (skill / "tests" / "expected_behavior.yaml").write_text(
        yaml.safe_dump([{"prompt": "p", "expected_behavior": ["does X", "does X"]}]),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unique text"):
        ST.load_cases(skill / "tests" / "expected_behavior.yaml")


# --------------------------------------------------------------------------- #
# Fix 4: frontmatter name in provenance
# --------------------------------------------------------------------------- #

def _make_renamed_skill(tmp_path):
    """Skill in renamed-dir with SKILL.md declaring name: declared-name."""
    skill = tmp_path / "renamed-dir"
    (skill / "tests").mkdir(parents=True)
    (skill / "tests" / "expected_behavior.yaml").write_text(
        yaml.safe_dump([{"prompt": "do the task", "expected_behavior": ["does X"]}]),
        encoding="utf-8",
    )
    (skill / "SKILL.md").write_text(
        "---\nname: declared-name\ndescription: a test skill\n---\n# declared-name\n",
        encoding="utf-8",
    )
    return skill


def test_grade_behavior_provenance_uses_frontmatter_name(monkeypatch, tmp_path):
    skill = _make_renamed_skill(tmp_path)
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "ok"},
    ]})
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out))
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    prov = data["provenance"]
    assert prov["skill_name"] == "declared-name", (
        f"Expected 'declared-name' (frontmatter), got {prov['skill_name']!r}"
    )
    assert prov["skill_name"] != skill.name, "Must not fall back to directory name when SKILL.md declares a name"


def test_grade_behavior_provenance_falls_back_to_dir_name_without_skill_md(monkeypatch, tmp_path):
    skill = _make_skill(tmp_path)  # no SKILL.md
    _fake_claude(monkeypatch, {"expectations": [
        {"text": "does X", "passed": True, "evidence": "ok"},
        {"text": "does Y", "passed": True, "evidence": "ok"},
    ]})
    transcript = tmp_path / "t.md"
    transcript.write_text(_COMPLETE_TRANSCRIPT, encoding="utf-8")
    out = tmp_path / "grading.json"
    rc = ST.grade_behavior(skill, transcript, None, str(out))
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["provenance"]["skill_name"] == skill.name
