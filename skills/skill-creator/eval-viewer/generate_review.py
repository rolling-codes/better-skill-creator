#!/usr/bin/env python3
"""Generate and serve a review page for eval results.

Reads the workspace directory, discovers runs (directories with outputs/),
embeds all output data into a self-contained HTML page, and serves it via
a tiny HTTP server. Feedback auto-saves to feedback.json in the workspace.

Usage:
    python generate_review.py <workspace-path> [--port PORT] [--skill-name NAME]
    python generate_review.py <workspace-path> --previous-feedback /path/to/old/feedback.json

No dependencies beyond the Python stdlib are required.
"""

import argparse
import base64
import json
import math
import mimetypes
import os
import re
import signal
import stat
import tempfile
import subprocess
import sys
import time
import webbrowser
from functools import partial
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

# Files to exclude from output listings
METADATA_FILES = {"transcript.md", "user_notes.md", "metrics.json"}

# Cap feedback writes. The viewer is bound to loopback, but another page in the
# same browser can still POST here unless Origin and Content-Type are checked.
MAX_FEEDBACK_BYTES = 1_048_576
DRAIN_SECONDS = 2.0  # overall budget for consuming a body before an early error reply


def feedback_origin_allowed(origin: str | None, port: int) -> bool:
    """Allow only the loopback page this server is actually serving."""
    if not origin or not isinstance(port, int):
        return False
    allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    if port == 80:
        allowed.update({"http://127.0.0.1", "http://localhost"})
    return origin in allowed

# Extensions we render as inline text
TEXT_EXTENSIONS = {
    ".txt", ".md", ".json", ".csv", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".yaml", ".yml", ".xml", ".html", ".css", ".sh", ".rb", ".go", ".rs",
    ".java", ".c", ".cpp", ".h", ".hpp", ".sql", ".r", ".toml",
}

# Extensions we render as inline images
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}

# MIME type overrides for common types
MIME_OVERRIDES = {
    ".svg": "image/svg+xml",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


MAX_PREVIEW_BYTES = 4 * 1024 * 1024
MAX_WORKSPACE_ENTRIES = 4096
MAX_PREVIEW_TOTAL = 32 * 1024 * 1024
MAX_PREVIEW_RUNS = 64


def _read_bytes(path: Path, root: Path | None = None) -> bytes:
    """Read bounded regular evidence; reject observed links and require a stable tree."""
    # Inspect lexical components first: resolving a cyclic link raises
    # RuntimeError on Python 3.12 instead of the OSError used by callers.
    for component in (path, *path.parents):
        if component.is_symlink() or component.is_junction():
            raise OSError("Linked preview input")
    try:
        boundary = (root or path.parent).resolve()
        if not path.resolve().is_relative_to(boundary):
            raise OSError("Preview escapes workspace")
    except RuntimeError as exc:
        raise OSError("Unresolvable preview input") from exc
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("Preview must be a regular file")
        data = stream.read(MAX_PREVIEW_BYTES + 1)
    if len(data) > MAX_PREVIEW_BYTES:
        raise OSError("Preview exceeds byte allowance")
    return data


def _read_text(path: Path, root: Path | None = None) -> str:
    # Preserve Path.read_text's universal newline behavior after bounded reads.
    return _read_bytes(path, root).decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _decode_json(data: str | bytes) -> dict:
    """Reject non-object or deeply nested optional inputs before rendering."""
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    pending: list[tuple[object, int]] = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 64:
            raise ValueError("JSON nesting allowance exceeded")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value


def get_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in MIME_OVERRIDES:
        return MIME_OVERRIDES[ext]
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def find_runs(workspace: Path) -> list[dict]:
    """Discover bounded runs without following linked directories."""
    found: list[dict] = []
    pending = [(workspace, 0)]
    entries = total = 0
    while pending:
        current, depth = pending.pop()
        if current.is_symlink() or current.is_junction():
            continue
        if depth > 64:
            raise ValueError("Workspace depth allowance exceeded")
        if (current / "outputs").is_dir():
            run = build_run(workspace, current)
            if run:
                total += len(json.dumps(run))
                if total > MAX_PREVIEW_TOTAL or len(found) >= MAX_PREVIEW_RUNS:
                    raise ValueError("Workspace preview allowance exceeded")
                found.append(run)
            continue
        with os.scandir(current) as children:
            for child in children:
                entries += 1
                if entries > MAX_WORKSPACE_ENTRIES:
                    raise ValueError("Workspace entry allowance exceeded")
                path = Path(child.path)
                if (not child.is_symlink() and not path.is_junction()
                        and child.is_dir(follow_symlinks=False)
                        and child.name not in {"node_modules", ".git", "__pycache__", "skill", "inputs"}):
                    pending.append((path, depth + 1))
    def order(row: dict) -> tuple[int | float, str]:
        identifier = row.get("eval_id")
        if type(identifier) is int:
            return identifier, str(row["id"])
        if type(identifier) is float and math.isfinite(identifier):
            return identifier, str(row["id"])
        return float("inf"), str(row["id"])

    found.sort(key=order)
    return found


def build_run(root: Path, run_dir: Path) -> dict | None:
    """Build a run dict with prompt, outputs, and grading data."""
    prompt = ""
    eval_id = None

    # Try eval_metadata.json
    for candidate in [run_dir / "eval_metadata.json", run_dir.parent / "eval_metadata.json"]:
        if candidate.exists():
            try:
                metadata = _decode_json(_read_text(candidate, root))
                prompt = metadata.get("prompt", "")
                eval_id = metadata.get("eval_id")
            except (ValueError, OSError, RecursionError) as exc:
                print(f"Warning: could not read {candidate}; skipping eval metadata ({exc})", file=sys.stderr)
            if prompt:
                break

    # Fall back to transcript.md
    if not prompt:
        for candidate in [run_dir / "transcript.md", run_dir / "outputs" / "transcript.md"]:
            if candidate.exists():
                try:
                    text = _read_text(candidate, root)
                    match = re.search(r"## Eval Prompt\n\n([\s\S]*?)(?=\n##|$)", text)
                    if match:
                        prompt = match.group(1).strip()
                except (OSError, UnicodeDecodeError) as exc:
                    print(f"Warning: could not read {candidate}; skipping transcript ({exc})", file=sys.stderr)
                if prompt:
                    break

    if not prompt:
        prompt = "(No prompt found)"

    run_id = str(run_dir.relative_to(root)).replace("/", "-").replace("\\", "-")

    # Collect output files
    outputs_dir = run_dir / "outputs"
    output_files: list[dict] = []
    if outputs_dir.is_dir():
        if (outputs_dir.is_symlink() or outputs_dir.is_junction()
                or not outputs_dir.resolve().is_relative_to(root.resolve())):
            raise ValueError("Linked output directory")
        paths = []
        with os.scandir(outputs_dir) as children:
            for child in children:
                if len(paths) >= MAX_WORKSPACE_ENTRIES:
                    raise ValueError("Output entry allowance exceeded")
                paths.append(Path(child.path))
        total = 0
        for f in sorted(paths):
            if f.name not in METADATA_FILES and (f.is_file() or f.is_symlink() or f.is_junction()):
                output = embed_file(f, root)
                total += len(json.dumps(output).encode("utf-8"))
                if total > MAX_PREVIEW_TOTAL:
                    raise ValueError("Run output preview allowance exceeded")
                output_files.append(output)

    # Load grading if present
    grading = None
    for candidate in [run_dir / "grading.json", run_dir.parent / "grading.json"]:
        if candidate.exists():
            try:
                grading = _decode_json(_read_text(candidate, root))
            except (ValueError, OSError, RecursionError) as exc:
                print(f"Warning: could not read {candidate}; run shown ungraded ({exc})", file=sys.stderr)
            if grading:
                break

    return {
        "id": run_id,
        "prompt": prompt,
        "eval_id": eval_id,
        "outputs": output_files,
        "grading": grading,
    }


def embed_file(path: Path, root: Path | None = None) -> dict:
    """Read a file and return an embedded representation."""
    ext = path.suffix.lower()
    mime = get_mime_type(path)

    if ext in TEXT_EXTENSIONS:
        try:
            content = _read_bytes(path, root).decode("utf-8", errors="replace")
        except OSError:
            content = "(Error reading file)"
        return {
            "name": path.name,
            "type": "text",
            "content": content,
        }
    elif ext in IMAGE_EXTENSIONS:
        try:
            raw = _read_bytes(path, root)
            b64 = base64.b64encode(raw).decode("ascii")
        except OSError:
            return {"name": path.name, "type": "error", "content": "(Error reading file)"}
        return {
            "name": path.name,
            "type": "image",
            "mime": mime,
            "data_uri": f"data:{mime};base64,{b64}",
        }
    elif ext == ".pdf":
        try:
            raw = _read_bytes(path, root)
            b64 = base64.b64encode(raw).decode("ascii")
        except OSError:
            return {"name": path.name, "type": "error", "content": "(Error reading file)"}
        return {
            "name": path.name,
            "type": "pdf",
            "data_uri": f"data:{mime};base64,{b64}",
        }
    elif ext == ".xlsx":
        try:
            raw = _read_bytes(path, root)
            b64 = base64.b64encode(raw).decode("ascii")
        except OSError:
            return {"name": path.name, "type": "error", "content": "(Error reading file)"}
        return {
            "name": path.name,
            "type": "xlsx",
            "data_b64": b64,
        }
    else:
        # Binary / unknown — base64 download link
        try:
            raw = _read_bytes(path, root)
            b64 = base64.b64encode(raw).decode("ascii")
        except OSError:
            return {"name": path.name, "type": "error", "content": "(Error reading file)"}
        return {
            "name": path.name,
            "type": "binary",
            "mime": mime,
            "data_uri": f"data:{mime};base64,{b64}",
        }


def load_previous_iteration(workspace: Path) -> dict[str, dict]:
    """Load previous iteration's feedback and outputs.

    Returns a map of run_id -> {"feedback": str, "outputs": list[dict]}.
    """
    result: dict[str, dict] = {}

    # Load feedback
    feedback_map: dict[str, str] = {}
    feedback_path = workspace / "feedback.json"
    if feedback_path.exists():
        try:
            data = _decode_json(_read_text(feedback_path, workspace))
            if not isinstance(data.get("reviews", []), list):
                raise ValueError("Expected reviews list")
            feedback_map = {
                r["run_id"]: r["feedback"]
                for r in data.get("reviews", [])
                if isinstance(r, dict) and isinstance(r.get("run_id"), str)
                and isinstance(r.get("feedback"), str) and r["feedback"].strip()
            }
        except (ValueError, OSError, RecursionError) as exc:
            print(f"Warning: could not read {feedback_path}; skipping prior feedback ({exc})", file=sys.stderr)

    # Load runs (to get outputs)
    prev_runs = find_runs(workspace)
    for run in prev_runs:
        result[run["id"]] = {
            "feedback": feedback_map.get(run["id"], ""),
            "outputs": run.get("outputs", []),
        }

    # Also add feedback for run_ids that had feedback but no matching run
    for run_id, fb in feedback_map.items():
        if run_id not in result:
            result[run_id] = {"feedback": fb, "outputs": []}

    return result


def generate_html(
    runs: list[dict],
    skill_name: str,
    previous: dict[str, dict] | None = None,
    benchmark: dict | None = None,
) -> str:
    """Generate the complete standalone HTML page with embedded data."""
    template_path = Path(__file__).parent / "viewer.html"
    template = template_path.read_text(encoding="utf-8")

    # Build previous_feedback and previous_outputs maps for the template
    previous_feedback: dict[str, str] = {}
    previous_outputs: dict[str, list[dict]] = {}
    if previous:
        for run_id, data in previous.items():
            if data.get("feedback"):
                previous_feedback[run_id] = data["feedback"]
            if data.get("outputs"):
                previous_outputs[run_id] = data["outputs"]

    embedded = {
        "skill_name": skill_name,
        "runs": runs,
        "previous_feedback": previous_feedback,
        "previous_outputs": previous_outputs,
    }
    if benchmark:
        embedded["benchmark"] = benchmark

    # json.dumps defaults to ensure_ascii=True, so every non-ASCII character
    # (including the JS line terminators U+2028/U+2029) is already escaped.
    # Only the ASCII HTML-significant characters stay literal, so neutralize
    # those to stop run content from closing the <script> element. The \\uXXXX
    # escapes are valid JSON and parse back unchanged at runtime.
    data_json = (
        json.dumps(embedded)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    return template.replace("/*__EMBEDDED_DATA__*/", f"const EMBEDDED_DATA = {data_json};")


# ---------------------------------------------------------------------------
# HTTP server (stdlib only, zero dependencies)
# ---------------------------------------------------------------------------

def _kill_port(port: int) -> None:
    """Kill any process listening on the given port."""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f":{port}"],
            capture_output=True, text=True, timeout=5,
        )
        for pid_str in result.stdout.strip().split("\n"):
            if pid_str.strip():
                try:
                    os.kill(int(pid_str.strip()), signal.SIGTERM)
                except (ProcessLookupError, ValueError):
                    pass  # reason: best-effort port cleanup; a gone/invalid pid is fine
        if result.stdout.strip():
            time.sleep(0.5)
    except subprocess.TimeoutExpired:
        pass  # reason: lsof timed out; proceed without freeing the port
    except FileNotFoundError:
        print("Note: lsof not found, cannot check if port is in use", file=sys.stderr)

class ReviewHandler(BaseHTTPRequestHandler):
    """Serves the review HTML and handles feedback saves.

    Regenerates the HTML on each page load so that refreshing the browser
    picks up new eval outputs without restarting the server.
    """

    # StreamRequestHandler applies this to the request socket. A client that
    # announces a body and then stalls cannot hold the single-threaded server.
    timeout = 10

    def __init__(
        self,
        workspace: Path,
        skill_name: str,
        feedback_path: Path,
        previous: dict[str, dict],
        benchmark_path: Path | None,
        *args,
        **kwargs,
    ):
        self.workspace = workspace
        self.skill_name = skill_name
        self.feedback_path = feedback_path
        self.previous = previous
        self.benchmark_path = benchmark_path
        super().__init__(*args, **kwargs)

    def _host_allowed(self) -> bool:
        headers = self.headers.get_all("Host", [])
        address = self.server.server_address
        port = address[1] if isinstance(address, tuple) else 0
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        return len(headers) == 1 and headers[0] in allowed

    def do_GET(self) -> None:
        """Serve the refreshed review page or saved feedback, returning 404 otherwise."""
        if not self._host_allowed():
            self.send_error(403, "Host is not allowed")
            return
        if self.path == "/" or self.path == "/index.html":
            # Regenerate HTML on each request (re-scans workspace for new outputs)
            try:
                runs = find_runs(self.workspace)
            except (OSError, ValueError, RecursionError):
                self._json_response(422, {"error": "Workspace cannot be previewed safely"})
                return
            benchmark = None
            if self.benchmark_path and self.benchmark_path.exists():
                try:
                    benchmark = _decode_json(_read_text(self.benchmark_path))
                except (ValueError, OSError, RecursionError) as exc:
                    print(f"Warning: could not read {self.benchmark_path}; benchmark omitted ({exc})", file=sys.stderr)
            html = generate_html(runs, self.skill_name, self.previous, benchmark)
            content = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        elif self.path == "/api/feedback":
            data = b"{}"
            if self.feedback_path.exists():
                try:
                    data = _read_bytes(self.feedback_path, self.workspace)
                    _decode_json(data)
                except (OSError, ValueError, RecursionError):
                    self._json_response(422, {"error": "Saved feedback cannot be read safely"})
                    return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_error(404)

    def _json_response(self, status: int, payload: dict) -> None:
        resp = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def _discard_body(self) -> None:
        """Read a declared (bounded) request body before replying early.

        Closing with unread bytes makes the OS reset the connection, and on Windows the
        client then sees ConnectionAbortedError instead of the 4xx status.
        """
        self.close_connection = True
        raw_len = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            return
        if not (raw_len.isdigit() and len(raw_len) <= 10 and int(raw_len) <= MAX_FEEDBACK_BYTES):
            return
        # The server is single-threaded, so the drain has its own overall deadline: a client that
        # drips bytes just under the per-recv timeout must not hold it for longer than this.
        deadline = time.monotonic() + DRAIN_SECONDS
        remaining = int(raw_len)
        previous = self.connection.gettimeout()
        try:
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.connection.settimeout(left)
                chunk = self.rfile.read1(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, TimeoutError):
            pass  # reason: best-effort drain; the caller is already replying with an error status
        finally:
            self.connection.settimeout(previous)

    def do_POST(self) -> None:
        """Save review feedback as JSON and return the result to the client."""
        if not self._host_allowed():
            self._discard_body()
            self._json_response(403, {"error": "Host is not allowed"})
            return
        if self.path != "/api/feedback":
            self.send_error(404)
            return
        address = self.server.server_address
        port = address[1] if isinstance(address, tuple) else 0
        if not feedback_origin_allowed(self.headers.get("Origin"), port):
            self._discard_body()
            self._json_response(403, {"error": "Origin is not allowed"})
            return
        media = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if media != "application/json":
            self._discard_body()
            self._json_response(415, {"error": "Content-Type must be application/json"})
            return
        raw_len = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            self.close_connection = True
            self._json_response(400, {"error": "Expected one Content-Length body"})
            return
        if not raw_len.isdigit() or len(raw_len) > 10:
            self._json_response(411, {"error": "Content-Length is required"})
            return
        length = int(raw_len)
        if length > MAX_FEEDBACK_BYTES:
            self.close_connection = True
            self._json_response(413, {"error": "Feedback body is too large"})
            return
        connection = getattr(self, "connection", None)
        previous = connection.gettimeout() if connection is not None else None
        try:
            deadline = time.monotonic() + (self.timeout or 10)
            remaining, chunks = length, []
            while remaining:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("Body deadline exceeded")
                if connection is not None:
                    connection.settimeout(left)
                read = getattr(self.rfile, "read1", self.rfile.read)
                chunk = read(min(remaining, 65536))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            body = b"".join(chunks)
        except OSError:
            self._json_response(408, {"error": "Timed out reading the request body"})
            return
        finally:
            if connection is not None:
                connection.settimeout(previous)
        if len(body) != length:
            self._json_response(400, {"error": "Incomplete request body"})
            return
        try:
            data = _decode_json(body)
            if not isinstance(data.get("reviews"), list):
                raise ValueError("Expected JSON object with 'reviews' list")
            rendered = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
            # Validate UTF-8 before creating any temporary output.
            if len(rendered.encode("utf-8")) > MAX_PREVIEW_BYTES:
                self._json_response(413, {"error": "Saved feedback would exceed read allowance"})
                return
        except (ValueError, RecursionError):
            self._json_response(400, {"error": "Invalid feedback JSON"})
            return
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", delete=False,
                                             dir=self.feedback_path.parent, prefix=".feedback-") as stream:
                temporary = Path(stream.name)
                stream.write(rendered)
            os.replace(temporary, self.feedback_path)
        except OSError:
            self._json_response(500, {"error": "Cannot save feedback"})
            return
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self._json_response(200, {"ok": True})

    def log_message(self, format: str, *args: object) -> None:
        # Suppress request logging to keep terminal clean
        pass


def main() -> None:
    """Parse CLI options and export a static review page or serve it locally."""
    parser = argparse.ArgumentParser(description="Generate and serve eval review")
    parser.add_argument("workspace", type=Path, help="Path to workspace directory")
    parser.add_argument("--port", "-p", type=int, default=3117, help="Server port (default: 3117)")
    parser.add_argument("--skill-name", "-n", type=str, default=None, help="Skill name for header")
    parser.add_argument(
        "--previous-workspace", type=Path, default=None,
        help="Path to previous iteration's workspace (shows old outputs and feedback as context)",
    )
    parser.add_argument(
        "--benchmark", type=Path, default=None,
        help="Path to benchmark.json to show in the Benchmark tab",
    )
    parser.add_argument(
        "--static", "-s", type=Path, default=None,
        help="Write standalone HTML to this path instead of starting a server",
    )
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    if not workspace.is_dir():
        print(f"Error: {workspace} is not a directory", file=sys.stderr)
        sys.exit(1)

    runs = find_runs(workspace)
    if not runs:
        print(f"No runs found in {workspace}", file=sys.stderr)
        sys.exit(1)

    skill_name = args.skill_name or workspace.name.replace("-workspace", "")
    feedback_path = workspace / "feedback.json"

    previous: dict[str, dict] = {}
    if args.previous_workspace:
        previous = load_previous_iteration(args.previous_workspace.resolve())

    benchmark_path = args.benchmark.resolve() if args.benchmark else None
    benchmark = None
    if benchmark_path and benchmark_path.exists():
        try:
            benchmark = _decode_json(_read_text(benchmark_path))
        except (ValueError, OSError, RecursionError) as exc:
            print(f"Warning: could not read {benchmark_path}; benchmark omitted ({exc})", file=sys.stderr)

    if args.static:
        html = generate_html(runs, skill_name, previous, benchmark)
        args.static.parent.mkdir(parents=True, exist_ok=True)
        args.static.write_text(html, encoding="utf-8")
        print(f"\n  Static viewer written to: {args.static}\n")
        sys.exit(0)

    # Never terminate an unrelated process to acquire its listening port.
    port = args.port
    handler = partial(ReviewHandler, workspace, skill_name, feedback_path, previous, benchmark_path)
    try:
        server = HTTPServer(("127.0.0.1", port), handler)
    except OSError:
        # Requested port is unavailable; let the OS choose a free one.
        server = HTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]

    url = f"http://localhost:{port}"
    print(f"\n  Eval Viewer")
    print(f"  ─────────────────────────────────")
    print(f"  URL:       {url}")
    print(f"  Workspace: {workspace}")
    print(f"  Feedback:  {feedback_path}")
    if previous:
        print(f"  Previous:  {args.previous_workspace} ({len(previous)} runs)")
    if benchmark_path:
        print(f"  Benchmark: {benchmark_path}")
    print(f"\n  Press Ctrl+C to stop.\n")

    webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


if __name__ == "__main__":
    main()
