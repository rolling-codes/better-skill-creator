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
    # A discoverable shim stays on PATH. The child mocks the control call and
    # forbids a real subprocess, so the test does not depend on deleting launchers.
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    marker = tmp_path / "claude-called"
    (shim_dir / "claude.cmd").write_text(f'@echo called > "{marker}"\n', encoding="utf-8")
    env = dict(os.environ)
    env["PATH"] = str(shim_dir) + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = str(TOOLKIT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "cp1252"
    env["PYTHONUTF8"] = "0"
    child = tmp_path / "child.py"
    child.write_text(
        "import sys\n"
        "from unittest.mock import patch\n"
        "from scripts import run_eval\n"
        "from scripts.structured_logging import ErrorCategory, QueryOutcome\n"
        f"sys.argv = ['run_eval', '--eval-set', {str(eval_set)!r}, '--skill-path', {str(skill)!r}]\n"
        "def infra(*args, **kwargs):\n"
        f"    if {error!r}:\n"
        "        raise ValueError('evaluation \\u2014 failed')\n"
        "    return QueryOutcome.failure(ErrorCategory.SUBPROCESS_CRASH, 'mocked')\n"
        "with patch.object(run_eval, '_check_infra', infra), "
        "patch('subprocess.Popen', side_effect=AssertionError('live subprocess forbidden')):\n"
        "    sys.exit(run_eval.main())\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(child)], cwd=TOOLKIT, capture_output=True, env=env, timeout=30,
    )
    assert proc.returncode == 1
    assert not marker.exists()
    assert b"\x97" not in proc.stdout + proc.stderr
    stdout = proc.stdout.decode("utf-8")
    stderr = proc.stderr.decode("utf-8")
    if error:
        assert "Error: evaluation \u2014 failed" in stderr
        assert stdout == ""
    else:
        result = json.loads(stdout)
        assert "\u2014" in result["description"]
        assert result["summary"]["infrastructure_failed"] is True
