"""Completion evidence must survive failed captures and optimistic model grades."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import authoring_eval as author
from scripts import skill_test as st


def _integrity(events: list[object]) -> dict:
    return st.verify_transcript_integrity(
        Path("capture.jsonl"), "\n".join(json.dumps(event) for event in events)
    )


@pytest.mark.parametrize("terminal", [
    {"type": "result", "is_error": True},
    {"type": "result", "subtype": "error_max_turns", "is_error": False},
    {"type": "result", "subtype": "error_during_execution"},
    {"type": "stop", "stop_reason": "max_tokens"},
    {"type": "done", "is_error": True},
    {"type": "result"},
    {"type": "done"},
])
def test_failed_terminal_cannot_complete_capture(terminal: dict) -> None:
    assert not _integrity([{"type": "assistant", "content": "Working"}, terminal])["complete"]


@pytest.mark.parametrize("tail", [
    {"type": "assistant", "content": "More work"},
    {"type": "result", "subtype": "success"},
    {"type": "tool_use", "id": "late"},
    ["not an event"],
])
def test_events_after_session_terminal_invalidate_capture(tail: object) -> None:
    events = [{"type": "assistant", "content": "Working"},
              {"type": "result", "subtype": "success"}, tail]
    assert not _integrity(events)["complete"]


def test_earlier_error_is_not_erased_by_successful_terminal() -> None:
    assert not _integrity([
        {"type": "assistant", "content": "Working"},
        {"type": "error", "message": "Interrupted capture"},
        {"type": "result", "subtype": "success"},
    ])["complete"]


@pytest.mark.parametrize("terminal", [
    {"type": "result", "subtype": "success", "is_error": False},
    {"type": "stop", "stop_reason": "end_turn"},
    {"type": "assistant", "message": {"role": "assistant", "content": "Done",
                                        "stop_reason": "end_turn"}},
])
def test_successful_structured_capture_remains_complete(terminal: dict) -> None:
    assert _integrity([{"type": "assistant", "content": "Working"}, terminal])["complete"]


def test_turn_end_does_not_complete_later_unfinished_turn() -> None:
    assert not _integrity([
        {"type": "assistant", "content": "First answer", "stop_reason": "end_turn"},
        {"type": "user", "content": "Continue"},
        {"type": "assistant", "content": "Working"},
    ])["complete"]


def test_multiple_turns_can_finish_with_successful_result() -> None:
    assert _integrity([
        {"type": "assistant", "content": "First answer", "stop_reason": "end_turn"},
        {"type": "user", "content": "Continue"},
        {"type": "assistant", "content": "Done"},
        {"type": "result", "subtype": "success"},
    ])["complete"]


def test_recovered_tool_failure_does_not_invalidate_successful_capture() -> None:
    assert _integrity([
        {"type": "tool_use", "id": "first", "tool": "Read"},
        {"type": "tool_result", "tool_use_id": "first", "is_error": True, "content": "Missing file"},
        {"type": "assistant", "content": "Handled missing input"},
        {"type": "result", "subtype": "success", "is_error": False},
    ])["complete"]


@pytest.mark.parametrize("text", [
    "$ pytest\n2 passed\n", "```python\nprint('done')\n```\n",
    "PS C:\\work> pytest\n2 passed\n", "Assistant: Finished successfully.\n",
])
def test_plain_text_activity_is_not_completion_evidence(text: str) -> None:
    assert not st.verify_transcript_integrity(Path("capture.md"), text)["complete"]


@pytest.mark.parametrize("assertion", [
    "All operations are read-only.", "The working tree remains identical.",
    "Only the requested output exists.", "Runs the checks.",
])
def test_incomplete_trace_cannot_pass_assertions_regardless_of_wording(assertion: str) -> None:
    rows = st.validate_grading({"expectations": [
        {"text": assertion, "verdict": "PASS", "evidence": "Observed during capture"},
    ]}, [assertion], {"complete": False, "issues": ["Missing completion"]})
    assert rows[0]["verdict"] == "UNDETERMINED"
    assert rows[0]["passed"] is False


@pytest.mark.parametrize("transcript_supplied", [False, True])
def test_authoring_judge_applies_integrity_only_to_supplied_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transcript_supplied: bool,
) -> None:
    identity = author.prepare_run(tmp_path / "run", "sonnet")
    outputs = tmp_path / "run" / "outputs"
    (outputs / "report.txt").write_text("Report contents", encoding="utf-8")
    assertion = "All operations are read-only."
    transcript = tmp_path / "capture.md" if transcript_supplied else None
    if transcript is not None:
        transcript.write_text("$ inspect\nReport contents\n", encoding="utf-8")
    monkeypatch.setattr(author, "call_claude_text", lambda *args, **kwargs: json.dumps({
        "expectations": [{"text": assertion, "verdict": "PASS", "evidence": "Report contents"}],
    }))
    grade = author.judge_run({"prompt": "Inspect the report", "assertions": [assertion]},
                             outputs, transcript, identity, ("report-writer",))
    expected = "UNDETERMINED" if transcript_supplied else "PASS"
    assert grade["expectations"][0]["verdict"] == expected


def test_reviewed_artifact_check_does_not_require_transcript(tmp_path: Path) -> None:
    (tmp_path / "result.json").write_text('{"items":[]}', encoding="utf-8")
    assertion = "The item list is empty."
    checked = author.check_outputs({"assertions": [assertion], "verifiers": {
        assertion: {"reviewed": True, "kind": "json_value", "file": "result.json",
                    "pointer": "/items", "equals": []},
    }}, tmp_path)
    assert checked["expectations"][0]["passed"] is True
    assert not checked["dispatch_grader"]
