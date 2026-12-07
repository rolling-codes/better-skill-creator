"""Local adversarial checks for viewer reads and HTTP trust boundaries."""
from functools import partial
import http.client
from http.client import HTTPMessage
from http.server import HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import threading
import time

import pytest


def load_viewer():
    path = Path(__file__).resolve().parents[1] / "eval-viewer" / "generate_review.py"
    spec = importlib.util.spec_from_file_location("audited_viewer", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server(tmp_path: Path):
    viewer = load_viewer()
    feedback = tmp_path / "feedback.json"
    feedback.write_text('{"reviews": []}', encoding="utf-8")
    handler = partial(viewer.ReviewHandler, tmp_path, "demo", feedback, {}, None)
    httpd = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield viewer, httpd.server_address[1], feedback
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("hosts, expected", [
    (["127.0.0.1:{port}"], 200), (["localhost:{port}"], 200),
    ([], 403), (["evil.example:{port}"], 403), (["127.0.0.1:1"], 403),
    (["127.0.0.1:{port}", "127.0.0.1:{port}"], 403),
    (["127.0.0.1:{port}", "evil.example:{port}"], 403),
])
def test_real_http_requires_exact_single_host(server, hosts: list[str], expected: int) -> None:
    _viewer, port, _feedback = server
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest("GET", "/api/feedback", skip_host=True)
        for host in hosts:
            connection.putheader("Host", host.format(port=port))
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == expected
        content = response.read()
        if expected == 200:
            assert json.loads(content) == {"reviews": []}
    finally:
        connection.close()


@pytest.mark.parametrize("payload", [
    b'{"reviews": {}}', b'{"reviews": [}',
    b'{"reviews":' + b'[' * 100 + b'0' + b']' * 100 + b'}',
    b'{"reviews": ["\\ud800"]}',
])
def test_rejected_feedback_preserves_saved_file(server, payload: bytes) -> None:
    _viewer, port, feedback = server
    before = feedback.read_bytes()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("POST", "/api/feedback", payload, {
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        assert response.status == 400, response.read()
        response.read()
        assert feedback.read_bytes() == before
    finally:
        connection.close()


def test_failed_atomic_feedback_write_preserves_saved_file(server, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer, port, feedback = server
    before = feedback.read_bytes()

    def failed_replace(*args, **kwargs):
        raise OSError("Simulated atomic replacement failure")

    monkeypatch.setattr(viewer.os, "replace", failed_replace)
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("POST", "/api/feedback", b'{"reviews": ["new"]}', {
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        assert response.status == 500
        response.read()
        assert feedback.read_bytes() == before
        assert not list(feedback.parent.glob(".feedback-*"))
    finally:
        connection.close()


def test_accepted_origin_stalled_body_has_deadline(server, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer, port, _feedback = server
    monkeypatch.setattr(viewer.ReviewHandler, "timeout", 0.25)
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as connection:
        connection.sendall((
            f"POST /api/feedback HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
            "Content-Length: 10\r\n\r\n"
        ).encode("ascii"))
        response = connection.recv(4096)
    assert b" 408 " in response.split(b"\r\n", 1)[0]
    assert time.monotonic() - started < 3


def test_safe_reads_reject_oversized_and_unconfined_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer = load_viewer()
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_text("private", encoding="utf-8")
    with pytest.raises(OSError, match="escapes"):
        viewer._read_bytes(outside, root)
    monkeypatch.setattr(viewer, "MAX_PREVIEW_BYTES", 16)
    large = root / "large.txt"
    large.write_bytes(b"x" * 17)
    with pytest.raises(OSError, match="allowance"):
        viewer._read_bytes(large, root)


@pytest.mark.parametrize("parent", [False, True])
def test_safe_reads_reject_links(tmp_path: Path, parent: bool) -> None:
    viewer = load_viewer()
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "data.txt").write_text("private", encoding="utf-8")
    link = root / "linked"
    try:
        link.symlink_to(outside if parent else outside / "data.txt", target_is_directory=parent)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(OSError):
        viewer._read_bytes(link / "data.txt" if parent else link, root)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO creation unavailable")
def test_safe_reads_reject_fifo(tmp_path: Path) -> None:
    viewer = load_viewer()
    path = tmp_path / "data.txt"
    os.mkfifo(path)
    with pytest.raises(OSError, match="regular"):
        viewer._read_bytes(path, tmp_path)


def test_output_enumeration_is_bounded_before_sort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer = load_viewer()
    outputs = tmp_path / "run-1" / "outputs"
    outputs.mkdir(parents=True)
    for index in range(3):
        (outputs / f"{index}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(viewer, "MAX_WORKSPACE_ENTRIES", 2)
    with pytest.raises(ValueError, match="Output entry"):
        viewer.build_run(tmp_path, outputs.parent)


def test_total_run_output_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer = load_viewer()
    outputs = tmp_path / "run-1" / "outputs"
    outputs.mkdir(parents=True)
    for index in range(3):
        (outputs / f"{index}.txt").write_text("x" * 40, encoding="utf-8")
    monkeypatch.setattr(viewer, "MAX_PREVIEW_TOTAL", 160)
    with pytest.raises(ValueError, match="Run output"):
        viewer.build_run(tmp_path, outputs.parent)


def test_optional_nested_json_falls_back_and_runs_sort_numerically(tmp_path: Path) -> None:
    viewer = load_viewer()
    for name, identifier in [("run-a", 10), ("run-z", 2), ("run-b", None)]:
        run = tmp_path / name
        (run / "outputs").mkdir(parents=True)
        (run / "eval_metadata.json").write_text(json.dumps({"prompt": "p", "eval_id": identifier}), encoding="utf-8")
        (run / "grading.json").write_text('{"x":' + '[' * 100 + '0' + ']' * 100 + '}', encoding="utf-8")
    found = viewer.find_runs(tmp_path)
    assert [run["eval_id"] for run in found] == [2, 10, None]
    assert all(run["grading"] is None for run in found)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "localhost:80", "127.0.0.1:80"])
def test_default_http_port_accepts_canonical_host_and_origin(host: str) -> None:
    viewer = load_viewer()
    handler = viewer.ReviewHandler.__new__(viewer.ReviewHandler)
    handler.headers = HTTPMessage()
    handler.headers["Host"] = host
    handler.server = type("Server", (), {"server_address": ("127.0.0.1", 80)})()
    assert handler._host_allowed()
    assert viewer.feedback_origin_allowed(f"http://{host}", 80)
    handler.server = type("Server", (), {"server_address": ("127.0.0.1", 3117)})()
    assert not handler._host_allowed()
    assert not viewer.feedback_origin_allowed(f"http://{host}", 3117)


def test_cyclic_output_is_inert_before_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer = load_viewer()
    outputs = tmp_path / "run-1" / "outputs"
    outputs.mkdir(parents=True)
    path = outputs / "loop.txt"
    sibling = outputs / "valid.txt"
    sibling.write_text("valid sibling", encoding="utf-8")
    try:
        path.symlink_to("loop.txt")
    except OSError:
        pytest.skip("Symlink creation unavailable")
    original_resolve = Path.resolve

    def guarded_resolve(self: Path, *args, **kwargs):
        if self == path:
            raise AssertionError("Cyclic link must be rejected before resolve")
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    found = viewer.find_runs(tmp_path)
    assert found[0]["outputs"] == [
        {"name": "loop.txt", "type": "text", "content": "(Error reading file)"},
        {"name": "valid.txt", "type": "text", "content": "valid sibling"},
    ]
    handler = partial(viewer.ReviewHandler, tmp_path, "demo", tmp_path / "feedback.json", {}, None)
    httpd = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        for content in ("valid sibling", "refreshed sibling"):
            sibling.write_text(content, encoding="utf-8")
            connection = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
            try:
                connection.request("GET", "/")
                response = connection.getresponse()
                assert response.status == 200
                page = response.read().decode("utf-8")
                assert f'"content": "{content}"' in page
                assert '"name": "loop.txt", "type": "text", "content": "(Error reading file)"' in page
            finally:
                connection.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_feedback_expansion_is_rejected_and_boundary_round_trips(server, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer, port, feedback = server
    nested = [0] * 40000
    for _ in range(60):
        nested = [nested]
    payload = json.dumps({"reviews": nested}, separators=(",", ":")).encode("utf-8")
    assert len(payload) < viewer.MAX_FEEDBACK_BYTES
    before = feedback.read_bytes()

    def post(body: bytes) -> int:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("POST", "/api/feedback", body, {
                "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json",
            })
            response = connection.getresponse()
            response.read()
            return response.status
        finally:
            connection.close()

    assert post(payload) == 413
    assert feedback.read_bytes() == before
    assert not list(feedback.parent.glob(".feedback-*"))
    data = {"reviews": ["café"]}
    rendered = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    monkeypatch.setattr(viewer, "MAX_PREVIEW_BYTES", len(rendered))
    assert post(json.dumps(data).encode("utf-8")) == 200
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/api/feedback")
        response = connection.getresponse()
        assert response.status == 200
        assert json.loads(response.read()) == data
    finally:
        connection.close()
    assert feedback.read_bytes() == rendered
    monkeypatch.setattr(viewer, "MAX_PREVIEW_BYTES", len(rendered) - 1)
    assert post(json.dumps(data).encode("utf-8")) == 413
    assert feedback.read_bytes() == rendered


def test_cli_advertises_actual_ephemeral_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    viewer = load_viewer()
    outputs = tmp_path / "run-1" / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "ok.txt").write_text("ok", encoding="utf-8")
    urls = []
    addresses = []

    class Server(HTTPServer):
        def serve_forever(self, poll_interval: float = 0.5) -> None:
            addresses.append(self.server_address)
            self.server_close()

    monkeypatch.setattr(viewer, "HTTPServer", Server)
    monkeypatch.setattr(viewer.webbrowser, "open", urls.append)
    monkeypatch.setattr(viewer.sys, "argv", ["generate_review.py", str(tmp_path), "--port", "0"])
    viewer.main()
    assert addresses[0][1] != 0
    assert urls == [f"http://localhost:{addresses[0][1]}"]
