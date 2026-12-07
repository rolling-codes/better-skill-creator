"""Bounded subprocess transport shared by Claude evaluation and grading."""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from typing import Callable

from scripts.call_budget import CallBudget, result_usage
import time

MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_STDOUT_LINE_BYTES = 1024 * 1024
PIPE_CHUNK_BYTES = 4096


@dataclass
class ProcessResult:
    stdout: str = ""
    stderr: str = ""
    returncode: int | None = None
    timed_out: bool = False
    stopped: bool = False
    transport_error: str = ""


def claude_command(*args: str) -> list[str]:
    """Use the native binary, or bypass the npm shell shim when available."""
    path = shutil.which("claude")
    if not path:
        raise FileNotFoundError("Claude CLI not found; install Claude Code and rerun doctor.")
    if Path(path).suffix.lower() in (".cmd", ".bat", ".ps1"):
        pkg = Path(path).parent / "node_modules/@anthropic-ai/claude-code"
        # Current Claude Code ships a native binary; older npm builds shipped cli.js.
        native = pkg / "bin" / ("claude.exe" if os.name == "nt" else "claude")
        if native.is_file():
            return [str(native), *args]
        script = pkg / "cli.js"
        node = shutil.which("node")
        if script.is_file() and node:
            return [node, str(script), *args]
        raise FileNotFoundError("Install native Claude Code or repair its npm installation (bin/claude or cli.js missing).")
    return [path, *args]


def model_args(model: str | None) -> list[str]:
    if model is None:
        return []
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*(?:\[1m\])?", model):
        raise ValueError("Invalid model identifier")
    return ["--model", model]



_REQUIRED_EVAL_FLAGS = (
    "--print", "--output-format", "--verbose", "--include-partial-messages",
    "--tools", "--permission-mode", "--strict-mcp-config", "--mcp-config",
    "--settings", "--no-session-persistence", "--allowedTools", "--model",
)


def missing_eval_flags(help_text: str) -> list[str]:
    """Return eval flags absent from CLI help declarations, without running Claude.

    Descriptive prose mentioning a flag is not evidence of CLI support. Accept
    the documented kebab-case spelling of allowedTools as an equivalent alias.
    Transport failures and empty help must be handled by the caller.
    """
    declared = set()
    for line in help_text.splitlines():
        declaration = re.split(r"\s{2,}", line.strip(), maxsplit=1)[0]
        if declaration.startswith("-"):
            declared.update(re.findall(r"(?<!\S)--[A-Za-z][A-Za-z0-9-]*", declaration))
    if "--allowed-tools" in declared:
        declared.add("--allowedTools")
    return [flag for flag in _REQUIRED_EVAL_FLAGS if flag not in declared]


def isolation_args(tools: str = "") -> list[str]:
    """Isolate MCP servers and hooks without hiding project-level commands.

    --setting-sources is intentionally absent: passing an empty value clears
    project-level configuration including .claude/commands/, which hides the
    synthetic command files that trigger detection depends on.
    """
    args = ["--tools", tools, "--permission-mode", "dontAsk",
            "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}',
            "--settings", '{"disableAllHooks":true}', "--no-session-persistence"]
    if tools:
        args += ["--allowedTools", tools]
    return args


@contextmanager
def model_environment():
    """Use a disposable profile, forwarding only runtime needs and explicit auth.

    This is a tool/configuration boundary, not an OS sandbox. No local login
    profile, plugins, hooks, arbitrary API endpoints, or unrelated secrets are
    copied into the model process. Provide ANTHROPIC_API_KEY or
    CLAUDE_CODE_OAUTH_TOKEN explicitly for live runs.
    """
    with tempfile.TemporaryDirectory(prefix="bsc-model-") as temp:
        home = Path(temp)
        config = home / ".claude"
        config.mkdir(mode=0o700)
        work = home / "work"
        work.mkdir()
        allowed = {"PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "PATHEXT",
                   "LANG", "LC_ALL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}
        env = {k: v for k, v in os.environ.items() if k in allowed}
        env.update({"HOME": str(home), "USERPROFILE": str(home),
                    "APPDATA": str(home), "LOCALAPPDATA": str(home),
                    "XDG_CONFIG_HOME": str(home), "XDG_CACHE_HOME": str(home),
                    "TMPDIR": str(home), "TMP": str(home), "TEMP": str(home),
                    "CLAUDE_CONFIG_DIR": str(config), "PYTHONUTF8": "1"})
        yield env, work


def _terminate(process) -> None:
    # Always attempt group cleanup — the parent may have already exited while children survive.
    """Attempt process tree cleanup and wait briefly for the parent to exit."""
    if os.name == "nt" and getattr(process, "pid", None):
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass  # reason: best-effort kill of an already-dying process group
    elif os.name != "nt" and getattr(process, "pid", None):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass  # reason: process group already gone; nothing to kill
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass  # reason: process already reaped or unresponsive; caller does not block


def run_process(cmd, prompt: str, *, cwd: Path, timeout: float,
                on_line=None, capture_stdout=True, transcript: Path | None = None, env=None) -> ProcessResult:
    """Drain both pipes while a writer sends stdin; all waiting is bounded.

    on_line may return True to stop after an observed trigger. Such a stop is
    trigger evidence, not evidence that a behavior task completed.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    if env is None:
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        env["PYTHONUTF8"] = "1"
    saved = transcript.open("wb") if transcript else None
    if os.name == "nt":
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd),
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
        )
    else:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd),
            env=env,
            start_new_session=True,
        )
    result = ProcessResult()
    events = queue.Queue(maxsize=256)
    stop = threading.Event()
    threads = []
    deadline = time.monotonic() + timeout
    output_lock = threading.Lock()
    received_bytes = 0

    def put(item):
        """Queue a transport event, retrying while full until shutdown is requested."""
        while not stop.is_set():
            try:
                events.put(item, timeout=0.05)
                return
            except queue.Full:
                continue

    def reader(stream, kind):
        """Read bounded pipe chunks, preserving stdout lines for stream callbacks."""
        nonlocal received_bytes
        try:
            pending = bytearray()
            while not stop.is_set():
                # Popen's binary pipes provide read1. The fallback supports the
                # existing in-memory line adapters used by offline callers.
                data = stream.read1(PIPE_CHUNK_BYTES) if hasattr(stream, 'read1') else stream.readline()
                if not data:
                    break
                # Charge raw bytes from both pipes before buffering incomplete
                # lines. Queued events alone omit unfinished stdout fragments.
                with output_lock:
                    received_bytes += len(data)
                    exceeded = received_bytes > MAX_OUTPUT_BYTES
                if exceeded:
                    put(("error", "process exceeded output byte limit"))
                    return
                if kind != "stdout":
                    put((kind, data))
                    continue
                pending.extend(data)
                while pending:
                    newline = pending.find(b'\n')
                    length = newline + 1 if newline >= 0 else len(pending)
                    if length > MAX_STDOUT_LINE_BYTES:
                        put(("error", "stdout exceeded line byte limit"))
                        return
                    if newline < 0:
                        break
                    put((kind, bytes(pending[:length])))
                    del pending[:length]
            if pending and not stop.is_set():
                put((kind, bytes(pending)))
        except Exception as exc:
            put(("error", f"{kind} reader: {type(exc).__name__}"))
        finally:
            put((kind + "_end", ""))

    def writer():
        """Send the UTF-8 prompt and close stdin, tolerating a closed or missing pipe."""
        if process.stdin is None:
            return
        try:
            process.stdin.write(prompt.encode("utf-8"))
            process.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass  # reason: the exit status / completion stream decides success

    try:
        for fn, args in [(reader, (process.stdout,"stdout")),
                         (reader, (process.stderr,"stderr")), (writer, ())]:
            t = threading.Thread(target=fn, args=args, daemon=True)
            t.start(); threads.append(t)
        ended = set()
        while time.monotonic() < deadline:
            if len(ended) == 2 and process.poll() is not None:
                break
            try:
                kind, text = events.get(timeout=min(0.05, max(0.001, deadline-time.monotonic())))
            except queue.Empty:
                continue
            if kind.endswith("_end"):
                ended.add(kind)
            elif kind == "error":
                result.transport_error = text
                break
            else:
                data = text
                text = data.decode("utf-8", errors="replace")
                if kind == "stderr":
                    result.stderr = (result.stderr + text)[-65536:]
                    continue
                if saved:
                    saved.write(data)
                if capture_stdout:
                    result.stdout += text
                if on_line and on_line(text):
                    result.stopped = True
                    break
        else:
            result.timed_out = True
        result.returncode = process.poll()
    finally:
        stop.set()
        _terminate(process)
        for t in threads:
            t.join(timeout=0.5)
        # Avoid closing a pipe whose blocked reader owns its Python lock.
        if not any(t.is_alive() for t in threads):
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is None:
                    continue
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass  # reason: closing an already-closed/broken pipe is harmless
        if saved:
            saved.close()
    return result


def _observed_models(event: dict) -> list[str]:
    """Extract bounded provider model identifiers, never arbitrary response metadata."""
    usage = event.get('modelUsage')
    if not isinstance(usage, dict) or not 1 <= len(usage) <= 16:
        return []
    models = []
    for key, value in usage.items():
        identifier = value.get('canonicalModel', key) if isinstance(value, dict) else key
        if (not isinstance(identifier, str) or len(identifier) > 160
                or not re.fullmatch(r'claude-[A-Za-z0-9][A-Za-z0-9._-]*', identifier)):
            return []
        models.append(identifier)
    return sorted(set(models))


def call_claude_text(prompt: str, *, cwd: Path, timeout=60, model=None, budget=None, stage=None,
                     receipt_callback: Callable[[dict], None] | None = None,
                     max_cost_usd: float | None = None, effort: str | None = None) -> str:
    """Return Claude text from a disposable profile, charging one budget attempt.

    The cwd argument is retained for callers; execution uses a temporary directory.
    Raise TimeoutError on deadline expiry or RuntimeError on transport or exit failure.
    """
    if effort is not None and effort not in {'low', 'medium', 'high', 'xhigh', 'max'}:
        raise ValueError('Unsupported effort level')
    budget = budget if budget is not None else CallBudget(max_cost_usd=max_cost_usd)
    remaining = budget.remaining_cost_usd()
    if max_cost_usd is not None:
        if type(max_cost_usd) not in (int, float) or not 0 < max_cost_usd < float('inf'):
            raise ValueError('max-cost-usd must be a positive finite number')
        remaining = min(remaining, max_cost_usd) if remaining is not None else max_cost_usd
    json_mode = bool(stage or receipt_callback or remaining is not None)
    attempt = budget.consume(stage)
    receipt: dict = {'attempt': attempt, 'stage': stage, 'requested_model': model,
                     'observed_models': [], 'usage': {}, 'status': 'incomplete',
                     'is_error': True, 'error': 'launch_failure'}
    if effort is not None:
        receipt['effort'] = effort
    try:
        with model_environment() as (env, work):
            cost_args = ['--max-budget-usd', str(remaining)] if remaining is not None else []
            effort_args = ['--effort', effort] if effort is not None else []
            cmd = claude_command("-p", "--output-format", "json" if json_mode else "text",
                                 *isolation_args(), *model_args(model), *effort_args, *cost_args)
            result = run_process(cmd, prompt, cwd=work, timeout=timeout, env=env)
    except (OSError, ValueError, RuntimeError):
        if receipt_callback:
            receipt_callback(receipt)
        raise
    event = None
    cost_error: ValueError | None = None
    if json_mode:
        try:
            event = json.loads(result.stdout)
        except ValueError:
            event = None  # Invalid or absent telemetry is handled below.
        if isinstance(event, dict):
            receipt.update(observed_models=_observed_models(event), usage=result_usage(event))
            if stage or budget.max_cost_usd is not None:
                try:
                    budget.record_usage(attempt, receipt['usage'])
                except ValueError as exc:
                    # The charge remains recorded. A process failure is the
                    # actionable cause; unknown spend still blocks later calls.
                    cost_error = exc
    if result.timed_out:
        receipt['error'] = 'timeout'
        if receipt_callback:
            receipt_callback(receipt)
        raise TimeoutError("Claude request timed out")
    if result.transport_error or result.returncode != 0:
        receipt['error'] = 'transport_or_exit_failure'
        if receipt_callback:
            receipt_callback(receipt)
        raise RuntimeError(result.transport_error or f"Claude exited {result.returncode}; isolated runs require ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN")
    if json_mode:
        if not isinstance(event, dict) or event.get("is_error") or not isinstance(event.get("result"), str):
            receipt['error'] = 'invalid_result'
            if receipt_callback:
                receipt_callback(receipt)
            raise RuntimeError("Claude did not return a successful JSON result")
        if cost_error is not None:
            receipt['error'] = 'cost_unavailable_or_exhausted'
            if receipt_callback:
                receipt_callback(receipt)
            raise cost_error
        receipt.update(status='completed', is_error=False, error=None)
        if receipt_callback:
            receipt_callback(receipt)
        return event["result"]
    return result.stdout
