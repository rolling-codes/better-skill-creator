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
    {"type": "result", "is_error": False},
    {"type": "result", "stop_reason": "end_turn"},
    {"type": "stop", "stop_reason": "end_turn"},
    {"type": "end", "subtype": "success"},
    {"type": "done", "is_error": False},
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
    {"type": "result", "subtype": "success"},
])
def test_successful_structured_capture_remains_complete(terminal: dict) -> None:
    assert _integrity([{"type": "assistant", "content": "Working"}, terminal])["complete"]


@pytest.mark.parametrize("partial_messages", [False, True])
@pytest.mark.parametrize("session_result", [False, True])
def test_claude_turn_stop_requires_session_result_for_grading(
    partial_messages: bool, session_result: bool,
) -> None:
    """Identical completed model responses differ only by captured session result."""
    events = [
        {"type": "system", "subtype": "init", "session_id": "session-1"},
        {"type": "assistant", "session_id": "session-1", "parent_tool_use_id": None,
         "message": {"id": "msg-tool", "type": "message", "role": "assistant",
                     "content": [{"type": "tool_use", "id": "read-1", "name": "Read",
                                  "input": {"file_path": "report.txt"}}],
                     "stop_reason": "tool_use"}},
        {"type": "user", "session_id": "session-1", "parent_tool_use_id": None,
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "read-1", "content": "Report contents"}]}},
        {"type": "assistant", "session_id": "session-1", "parent_tool_use_id": None,
         "message": {"id": "msg-1", "type": "message", "role": "assistant",
                     "content": [{"type": "text", "text": "The report is ready."}],
                     "stop_reason": "end_turn"}},
    ]
    if partial_messages:
        events.extend([
            {"type": "stream_event", "session_id": "session-1", "parent_tool_use_id": None,
             "event": {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}},
            {"type": "stream_event", "session_id": "session-1", "parent_tool_use_id": None,
             "event": {"type": "message_stop"}},
        ])
    if session_result:
        events.append({"type": "result", "subtype": "success", "is_error": False,
                       "session_id": "session-1", "result": "The report is ready.",
                       "num_turns": 1, "duration_ms": 100, "duration_api_ms": 90,
                       "stop_reason": "end_turn"})
    integrity = _integrity(events)
    assert integrity["complete"] is session_result
    assertion = "All operations are read-only."
    rows = st.validate_grading({"expectations": [
        {"text": assertion, "verdict": "PASS", "evidence": "Observed capture"},
    ]}, [assertion], integrity)
    assert rows[0]["verdict"] == ("PASS" if session_result else "UNDETERMINED")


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
    assertion = ("All operations are read-only." if transcript_supplied
                 else "The report contains Report contents.")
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


def _tool_pair(style: str, tool_id: object = "read-1") -> tuple[dict, dict]:
    if style == "claude":
        return (
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": tool_id, "name": "Read", "input": {}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": "Report"}]}},
        )
    if style == "legacy":
        return (
            {"role": "assistant", "tool_calls": [
                {"id": tool_id, "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": tool_id, "content": "Report"},
        )
    return ({"type": "tool_use", "id": tool_id, "name": "Read"},
            {"type": "tool_result", "tool_use_id": tool_id, "content": "Report"})


def _tool_payload(event: dict, style: str, result: bool) -> dict:
    if style == "claude":
        return event["message"]["content"][0]
    if style == "legacy" and not result:
        return event["tool_calls"][0]
    return event


@pytest.mark.parametrize("style", ["top", "claude", "legacy"])
@pytest.mark.parametrize("result", [False, True])
@pytest.mark.parametrize("tool_id", [None, "", " ", [], {}, 1, True])
def test_malformed_tool_ids_are_incomplete_not_exceptions(
    style: str, result: bool, tool_id: object,
) -> None:
    use, reply = _tool_pair(style)
    payload = _tool_payload(reply if result else use, style, result)
    key = ("tool_call_id" if style == "legacy" else "tool_use_id") if result else "id"
    payload[key] = tool_id
    assert not _integrity([use, reply, {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("style", ["top", "claude", "legacy"])
@pytest.mark.parametrize("result", [False, True])
def test_missing_tool_id_is_incomplete(style: str, result: bool) -> None:
    use, reply = _tool_pair(style)
    payload = _tool_payload(reply if result else use, style, result)
    key = ("tool_call_id" if style == "legacy" else "tool_use_id") if result else "id"
    del payload[key]
    assert not _integrity([use, reply, {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("style", ["top", "claude", "legacy"])
@pytest.mark.parametrize("defect", ["duplicate-use", "duplicate-result", "orphan", "out-of-order", "unrelated"])
def test_tool_activity_must_match_exactly_once_in_order(style: str, defect: str) -> None:
    use, reply = _tool_pair(style)
    if defect == "duplicate-use":
        events = [use, use, reply]
    elif defect == "duplicate-result":
        events = [use, reply, reply]
    elif defect == "orphan":
        events = [reply]
    elif defect == "out-of-order":
        events = [reply, use]
    else:
        _, unrelated = _tool_pair(style, "unrelated")
        events = [use, unrelated]
    assert not _integrity([*events, {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("style", ["top", "claude", "legacy"])
def test_parallel_tools_can_return_in_reverse_order_and_recover_errors(style: str) -> None:
    use_a, reply_a = _tool_pair(style, "first")
    use_b, reply_b = _tool_pair(style, "second")
    _tool_payload(reply_a, style, True)["is_error"] = True
    assert _integrity([use_a, use_b, reply_b, reply_a,
                       {"type": "assistant", "content": "Handled missing input"},
                       {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("assistant", [
    {"type": "assistant"}, {"role": "assistant"},
    {"type": "assistant", "content": " "},
    {"type": "assistant", "message": {}},
    {"type": "assistant", "message": {"content": []}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": " "}]}},
    {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": ""}]}},
    {"type": "assistant", "tool_calls": []},
])
def test_empty_assistant_events_are_not_meaningful_activity(assistant: dict) -> None:
    assert not _integrity([assistant, {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("assistant", [
    {"type": "assistant", "content": "Error", "is_error": True},
    {"type": "message", "role": "assistant", "content": "Error", "is_error": True},
    {"type": "assistant", "message": {"role": "assistant", "content": "Error", "is_error": True}},
])
def test_assistant_error_is_not_erased_by_later_success(assistant: dict) -> None:
    assert not _integrity([assistant, {"type": "result", "subtype": "success"}])["complete"]


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("error", [None, "rate_limit", "max_output_tokens"])
def test_assistant_sdk_error_field_controls_integrity_and_grading(nested: bool, error: str | None) -> None:
    assistant = {
        "type": "assistant", "session_id": "session-1", "parent_tool_use_id": None,
        "message": {"type": "message", "role": "assistant", "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Report contents"}]},
    }
    target = assistant["message"] if nested else assistant
    target["error"] = error
    integrity = _integrity([assistant, {"type": "result", "subtype": "success", "is_error": False}])
    assert integrity["complete"] is (error is None)
    assertion = "The report contains Report contents."
    rows = st.validate_grading({"expectations": [
        {"text": assertion, "verdict": "PASS", "evidence": "Report contents"},
    ]}, [assertion], integrity)
    assert rows[0]["verdict"] == ("PASS" if error is None else "UNDETERMINED")


def test_partial_tool_preview_is_not_a_second_invocation() -> None:
    use, reply = _tool_pair("claude")
    preview = {"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
               "content_block": {"type": "tool_use", "id": "read-1", "name": "Read", "input": {}}}}
    assert _integrity([preview, use, reply, {"type": "result", "subtype": "success"}])["complete"]


def test_intermediate_generic_stop_does_not_end_claude_session() -> None:
    assert _integrity([
        {"type": "assistant", "content": "First answer"},
        {"type": "stop", "stop_reason": "end_turn"},
        {"type": "assistant", "content": "Final answer"},
        {"type": "result", "subtype": "success"},
    ])["complete"]
