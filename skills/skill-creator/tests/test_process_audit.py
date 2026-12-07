"""Offline regressions for process completion and hostile judge evidence."""
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import blind_judging as B
from scripts import claude_process as C
from scripts import run_eval as R
from scripts.structured_logging import ErrorCategory


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -1, 0])
def test_transport_rejects_unbounded_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeout: float,
) -> None:
    def forbidden_launch(*args, **kwargs):
        raise AssertionError("Invalid deadlines must be rejected before launch")

    monkeypatch.setattr(C.subprocess, "Popen", forbidden_launch)
    with pytest.raises(ValueError, match="positive"):
        C.run_process(["must-not-launch"], "", cwd=tmp_path, timeout=timeout)


@pytest.mark.parametrize("returncode", [7, None])
def test_observed_trigger_requires_successful_process_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, returncode: int | None,
) -> None:
    monkeypatch.setattr(R.uuid, "uuid4", lambda: SimpleNamespace(hex="deadbeef"))
    monkeypatch.setattr(R, "claude_command", lambda *args: ["fake", *args])
    monkeypatch.setattr(R, "model_environment", lambda: nullcontext(({}, tmp_path)))

    def unfinished_process(*args, on_line, **kwargs):
        on_line(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "demo-skill-deadbeef"}}
        ]}}))
        return C.ProcessResult(returncode=returncode)

    monkeypatch.setattr(R, "run_process", unfinished_process)
    outcome = R.run_single_query("q", "demo", "d", 1, str(tmp_path))
    assert not outcome.ok
    expected = ErrorCategory.SUBPROCESS_CRASH if returncode is not None else ErrorCategory.PARSING
    assert outcome.category == expected


@pytest.mark.parametrize("transcript", [
    '\ud800',
    '{"content":' + '[' * (sys.getrecursionlimit() + 100) + '"text"'
    + ']' * (sys.getrecursionlimit() + 100) + '}',
])
def test_unreadable_transcript_routes_to_human_review(transcript: str) -> None:
    packet, pending = B.judge_packet(
        ["The task is complete"], task="task", transcript=transcript,
        suffix=".jsonl", integrity={"complete": True}, outputs=None, identities=(),
    )
    assert packet is None
    assert pending[0]["verdict"] == "UNDETERMINED"
    assert pending[0]["passed"] is False


def test_unreadable_outputs_route_to_human_review(monkeypatch: pytest.MonkeyPatch) -> None:
    def inaccessible_outputs(*args, **kwargs):
        raise PermissionError("Evidence directory cannot be inspected")

    monkeypatch.setattr(B, "output_evidence", inaccessible_outputs)
    packet, pending = B.judge_packet(
        ["The task is complete"], task="task", transcript="Saved output",
        suffix=".md", integrity={"complete": True}, outputs=None, identities=(),
    )
    assert packet is None
    assert pending[0]["verdict"] == "UNDETERMINED"
    assert pending[0]["passed"] is False
