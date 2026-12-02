"""run_eval prints its result JSON with ensure_ascii=False, so its stdout must be
forced to UTF-8 regardless of the OS locale.

skill_test.py reads run_eval with encoding='utf-8'. On a legacy Windows codepage
(cp1252) the child would otherwise emit a non-ASCII character such as an em-dash
as the single byte 0x97, and the parent's UTF-8 reader thread crashes with a
UnicodeDecodeError. Reproduced portably by forcing PYTHONIOENCODING=cp1252 on the
child; the fix must override that at runtime.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parent.parent


def test_run_eval_forces_utf8_stdout_under_legacy_locale(tmp_path):
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: dash-skill\ndescription: uses an em—dash here\n---\n# x\n",
        encoding="utf-8",
    )
    eval_set = tmp_path / "e.json"
    eval_set.write_text(json.dumps([{"query": "q", "should_trigger": True}]), encoding="utf-8")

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

    proc = subprocess.run(
        [sys.executable, "-m", "scripts.run_eval", "--eval-set", str(eval_set),
         "--skill-path", str(skill), "--timeout", "5"],
        cwd=str(TOOLKIT), capture_output=True, env=env, timeout=120,
    )
    # The em-dash must survive as UTF-8 (bytes e2 80 94), never the cp1252 byte
    # 0x97 that a UTF-8 reader cannot decode.
    assert b"\x97" not in proc.stdout and b"\x97" not in proc.stderr
    decoded = proc.stdout.decode("utf-8")  # must not raise
    proc.stderr.decode("utf-8")
    assert "—" in decoded
