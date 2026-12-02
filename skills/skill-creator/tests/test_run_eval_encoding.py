"""Evaluation JSON and diagnostics use UTF-8 even on legacy Windows consoles."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("error", [False, True])
def test_run_eval_forces_utf8_under_legacy_locale(tmp_path: Path, error: bool) -> None:
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: dash-skill\ndescription: uses an em\u2014dash here\n---\n# x\n",
        encoding="utf-8",
    )
    eval_set = tmp_path / "e.json"
    eval_set.write_text(json.dumps([{"query": "q", "should_trigger": True}]), encoding="utf-8")
    # Keep a discoverable Windows shim on PATH to prove isolation does not rely
    # on filtering executable names or removing installed credentials.
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    marker = tmp_path / "claude-called"
    (shim_dir / "claude.cmd").write_text(f'@echo called > "{marker}"\n', encoding="utf-8")
    env = dict(os.environ)
    # Drop any directory that provides a `claude` executable so the eval fails its
    # infra check fast (no live model) but still prints its result JSON.
    names = ("claude", "claude.exe", "claude.cmd", "claude.bat")
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep)
        if p and not any((Path(p) / name).exists() for name in names)
    )
    # Simulate a non-UTF-8 console; the fix must reconfigure stdout at runtime.
    env["PYTHONIOENCODING"] = "cp1252"
    env["PYTHONUTF8"] = "0"
    mock = "side_effect=ValueError('evaluation \\u2014 failed')" if error else "return_value=False"
    # Mock in the child itself. Any accidental subprocess dispatch fails loudly,
    # regardless of installed .exe/.cmd/.bat/.ps1 launchers.
    code = (
        "import sys; from unittest.mock import patch; from scripts import run_eval; "
        f"sys.argv = {['run_eval', '--eval-set', str(eval_set), '--skill-path', str(skill)]!r}; "
        f"infra = patch.object(run_eval, '_check_infra', {mock}); infra.start(); "
        "dispatch = patch('subprocess.Popen', side_effect=AssertionError('live subprocess forbidden')); "
        "dispatch.start(); sys.exit(run_eval.main())"
    )
    # The em-dash must survive as UTF-8 (bytes e2 80 94), never the cp1252 byte
    # 0x97 that a UTF-8 reader cannot decode.
    assert b"\x97" not in proc.stdout and b"\x97" not in proc.stderr
    decoded = proc.stdout.decode("utf-8")  # must not raise
    proc.stderr.decode("utf-8")
    assert "—" in decoded
