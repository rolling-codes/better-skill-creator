"""Offline regressions for bounded subprocess output and cleanup."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import claude_process as CP


@pytest.mark.parametrize('mode', ['line', 'lines', 'stderr', 'invalid'])
def test_output_limits_stop_and_reap_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    """An endless local producer cannot exhaust memory or grow transcripts forever."""
    monkeypatch.setattr(CP, 'MAX_OUTPUT_BYTES', 32 * 1024)
    monkeypatch.setattr(CP, 'MAX_STDOUT_LINE_BYTES', 8 * 1024)
    processes: list[subprocess.Popen] = []
    original = subprocess.Popen

    def launch(*args, **kwargs):
        process = original(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(CP.subprocess, 'Popen', launch)
    # ASCII-only script avoids quoting and encoding differences on Windows.
    payload = {'line': 'b"x" * 4096', 'lines': 'b"x\\n" * 2048',
               'stderr': 'b"x" * 4096', 'invalid': 'bytes([255, 10]) * 2048'}[mode]
    stream = 'stderr' if mode == 'stderr' else 'stdout'
    script = f'import sys\nwhile True:\n sys.{stream}.buffer.write({payload})\n sys.{stream}.buffer.flush()\n'
    transcript = tmp_path / 'output.jsonl'
    result = CP.run_process([sys.executable, '-c', script], '', cwd=tmp_path,
                            timeout=10, capture_stdout=False, transcript=transcript)
    assert result.transport_error
    assert not result.timed_out
    assert result.stdout == ''
    assert transcript.stat().st_size <= CP.MAX_OUTPUT_BYTES
    assert processes[0].poll() is not None
    if mode == 'line':
        assert 'line byte limit' in result.transport_error


def test_chunked_stdout_preserves_utf8_lines_and_final_fragment(tmp_path: Path) -> None:
    """Callbacks retain complete lines and the final newline-free fragment."""
    expected = ('a' * (CP.PIPE_CHUNK_BYTES - 1) + '\N{EURO SIGN}\nlast').encode('utf-8')
    script = f'import sys; sys.stdout.buffer.write(bytes.fromhex("{expected.hex()}"))'
    lines: list[str] = []
    result = CP.run_process([sys.executable, '-c', script], '', cwd=tmp_path,
                            timeout=10, on_line=lambda line: lines.append(line))
    assert not result.transport_error
    assert result.returncode == 0
    assert result.stdout == expected.decode('utf-8')
    assert lines == expected.decode('utf-8').splitlines(keepends=True)


@pytest.mark.parametrize('capture', [False, True])
def test_unfinished_stdout_counts_toward_shared_pipe_budget(tmp_path: Path, monkeypatch, capture: bool) -> None:
    """Unqueued stdout plus stderr must fail on size, rather than wait for timeout."""
    monkeypatch.setattr(CP, 'MAX_OUTPUT_BYTES', 16 * 1024)
    monkeypatch.setattr(CP, 'MAX_STDOUT_LINE_BYTES', 8 * 1024)
    processes = []
    original = subprocess.Popen

    def launch(*args, **kwargs):
        process = original(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(CP.subprocess, 'Popen', launch)
    script = ('import sys,time\n'
              'sys.stdout.buffer.write(b"x" * 6144); sys.stdout.buffer.flush()\n'
              'sys.stderr.buffer.write(b"y" * 11264); sys.stderr.buffer.flush()\n'
              'time.sleep(20)\n')
    transcript = tmp_path / 'output.jsonl'
    result = CP.run_process([sys.executable, '-c', script], '', cwd=tmp_path, timeout=5,
                            capture_stdout=capture, transcript=transcript)
    assert result.transport_error == 'process exceeded output byte limit'
    assert not result.timed_out
    assert processes[0].poll() is not None
    assert transcript.stat().st_size <= CP.MAX_OUTPUT_BYTES


def test_exact_combined_budget_is_not_counted_again_when_queued(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(CP, 'MAX_OUTPUT_BYTES', 12288)
    script = ('import sys\n'
              'sys.stdout.buffer.write(b"x" * 4096); sys.stdout.buffer.flush()\n'
              'sys.stderr.buffer.write(b"y" * 8192); sys.stderr.buffer.flush()\n')
    result = CP.run_process([sys.executable, '-c', script], '', cwd=tmp_path, timeout=5)
    assert not result.transport_error
    assert not result.timed_out
    assert result.stdout == 'x' * 4096
    assert result.stderr == 'y' * 8192
