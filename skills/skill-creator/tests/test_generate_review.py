"""Malformed optional inputs must not prevent review generation."""
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_benchmark_renderer_escapes_malicious_values() -> None:
    """Execute the shipped encoder and renderer, including tooltip attributes."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to execute the viewer JavaScript")
    template = (Path(__file__).resolve().parent.parent / "eval-viewer/viewer.html").read_text(encoding="utf-8")
    encoder = template.split("    function escapeHtml(text) {", 1)[1].split("    // ---- View switching", 1)[0]
    renderer = template.split("    function renderBenchmark() {", 1)[1].split("    // ---- Start ----", 1)[0]
    payload = '<img src=x onerror=alert(1)>" onmouseover="alert(2)\'&'
    benchmark = {
        "metadata": {"skill_name": payload, "timestamp": payload,
                     "evals_run": [payload], "runs_per_configuration": payload},
        "run_summary": {payload: {"time_seconds": {"mean": 1, "stddev": 0},
                                  "tokens": {"mean": 10, "stddev": 0}}, "baseline": {},
                        "delta": {"pass_rate": payload, "time_seconds": payload, "tokens": payload}},
        "runs": [{"eval_id": 1, "eval_name": payload, "configuration": payload,
                  "run_number": payload, "result": {"pass_rate": 1, "passed": payload,
                  "total": payload, "errors": payload},
                  "expectations": [{"text": payload, "passed": True, "evidence": payload}]},
                 {"eval_id": 1, "configuration": "baseline", "run_number": 1,
                  "result": {"pass_rate": 0, "time_seconds": 1, "errors": 1}}],
        "notes": [payload],
    }
    # Supply only the DOM nodes used by renderBenchmark, keeping the real renderer.
    code = (
        "const elements = {}; const document = {getElementById: id => "
        "elements[id] ||= {style: {}, innerHTML: ''}};\n"
        + "const EMBEDDED_DATA = " + json.dumps({"benchmark": benchmark}) + ";\n"
        + "function escapeHtml(text) {" + encoder
        + "function renderBenchmark() {" + renderer
        + "renderBenchmark(); console.log(JSON.stringify({html: elements['benchmark-content'].innerHTML, "
        + "encoded: escapeHtml(\"&<>\\\"'\")}));"
    )
    proc = subprocess.run([node, "-e", code], capture_output=True, text=True,
                          encoding="utf-8", timeout=15, check=True)
    rendered = json.loads(proc.stdout)
    assert rendered["encoded"] == "&amp;&lt;&gt;&quot;&#39;"
    html = rendered["html"]
    assert "<img" not in html
    assert '" onmouseover="' not in html
    assert "&lt;img src=x onerror=alert(1)&gt;&quot; onmouseover=&quot;alert(2)&#39;&amp;" in html
    assert 'title="Run &lt;img' in html

VIEWER = Path(__file__).resolve().parent.parent / "eval-viewer" / "generate_review.py"
spec = importlib.util.spec_from_file_location("generate_review", VIEWER)
assert spec is not None and spec.loader is not None
viewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(viewer)


@pytest.mark.parametrize("filename", ["eval_metadata.json", "transcript.md", "grading.json"])
def test_invalid_utf8_run_input_uses_parent_or_transcript_fallback(tmp_path: Path, capsys: pytest.CaptureFixture[str], filename: str) -> None:
    """Malformed run inputs warn and fall back to parent metadata or transcripts."""
    run = tmp_path / "run-1"
    (run / "outputs").mkdir(parents=True)
    (run / filename).write_bytes(b"\xff")
    (tmp_path / "eval_metadata.json").write_text(
        '{"prompt": "parent prompt", "eval_id": 7}', encoding="utf-8")
    (tmp_path / "grading.json").write_text('{"summary": {"pass_rate": 1}}', encoding="utf-8")
    if filename == "transcript.md":
        (tmp_path / "eval_metadata.json").unlink()
        (run / "outputs" / "transcript.md").write_text(
            "## Eval Prompt\n\nfallback prompt", encoding="utf-8")
    result = viewer.build_run(tmp_path, run)
    assert result["prompt"] == ("fallback prompt" if filename == "transcript.md" else "parent prompt")
    assert result["grading"] == {"summary": {"pass_rate": 1}}
    assert str(run / filename) in capsys.readouterr().err


def test_invalid_utf8_previous_feedback_is_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Malformed prior feedback warns and leaves the run feedback empty."""
    (tmp_path / "run-1" / "outputs").mkdir(parents=True)
    (tmp_path / "feedback.json").write_bytes(b"\xff")
    previous = viewer.load_previous_iteration(tmp_path)
    assert previous["run-1"]["feedback"] == ""
    assert "skipping prior feedback" in capsys.readouterr().err


def test_invalid_utf8_benchmark_static_generation_continues(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Static review export succeeds with a warning when benchmark UTF-8 is invalid."""
    (tmp_path / "run-1" / "outputs").mkdir(parents=True)
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_bytes(b"\xff")
    output = tmp_path / "review.html"
    monkeypatch.setattr(sys, "argv", [str(VIEWER), str(tmp_path), "--benchmark", str(benchmark),
                                      "--static", str(output)])
    with pytest.raises(SystemExit) as exc:
        viewer.main()
    assert exc.value.code == 0
    assert "<html" in output.read_text(encoding="utf-8").lower()
    assert "benchmark omitted" in capsys.readouterr().err


def test_invalid_utf8_benchmark_http_generation_continues(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The review handler serves HTML with a warning when benchmark UTF-8 is invalid."""
    benchmark = tmp_path / "benchmark.json"
    benchmark.write_bytes(b"\xff")
    handler = object.__new__(viewer.ReviewHandler)
    handler.path = "/"
    handler.workspace = tmp_path
    handler.skill_name = "test"
    handler.previous = {}
    handler.benchmark_path = benchmark
    handler.wfile = io.BytesIO()
    statuses: list[int] = []
    handler.send_response = statuses.append
    def send_header(keyword: str, value: str) -> None:
        pass

    handler.send_header = send_header
    handler.end_headers = lambda: None
    handler.do_GET()
    assert statuses == [200]
    assert b"<html" in handler.wfile.getvalue().lower()
    assert "benchmark omitted" in capsys.readouterr().err


def test_embedded_data_escapes_script_breakout() -> None:
    """Run-controlled content embedded in the <script> block must not be able to
    close the tag or break out of the JS string (stored XSS). json.dumps leaves
    '<', '>' and '&' literal, so '</script>' would otherwise pass through verbatim."""
    payload = "pwn</script><img src=x onerror=alert(1)>"
    html = viewer.generate_html(runs=[], skill_name=payload)
    # The raw break-out sequence must never reach the document verbatim.
    assert "pwn</script>" not in html
    assert "<img src=x onerror=alert(1)>" not in html
    # The data is preserved, just emitted as valid JS unicode escapes.
    assert "pwn\\u003c/script\\u003e" in html


def test_viewer_html_escapes_quotes_and_all_benchmark_values() -> None:
    """escapeHtml must neutralize quotes (it is interpolated inside a title=""
    attribute at the per-assertion evidence cell), and benchmark header/config
    values must be escaped before benchmark JSON can reach innerHTML."""
    html = (Path(VIEWER).parent / "viewer.html").read_text(encoding="utf-8")
    # escapeHtml escapes double and single quotes (attribute-context safety).
    assert "&quot;" in html
    assert "&#39;" in html
    # Benchmark values derived from user-controlled names are escaped on insertion.
    assert "escapeHtml(metadata.timestamp)" in html
    assert "escapeHtml(metadata.evals_run" in html
    assert "escapeHtml(configLabel)" in html
    # Header metadata and the per-assertion title attribute escape every
    # interpolated value, including the numeric fields (type contract is
    # implicit, so escape defensively in case the field ever carries a string).
    assert "escapeHtml(metadata.runs_per_configuration" in html
    assert "escapeHtml(run.run_number)" in html
    # Benchmark JSON is untrusted input: escape all dynamically interpolated
    # deltas and numeric-looking fields too, because manually prepared reports
    # do not enforce the documented numeric types.
    assert 'escapeHtml(delta.pass_rate || "—")' in html
    assert 'escapeHtml(delta.time_seconds ? delta.time_seconds + "s" : "—")' in html
    assert 'escapeHtml(delta.tokens || "—")' in html
    assert 'escapeHtml(r.passed || 0)' in html
    assert 'escapeHtml(r.total || 0)' in html
    assert 'escapeHtml(r.errors || 0)' in html
    # The old unescaped insertions are gone.
    assert '"<td>" + configLabel + "</td>"' not in html
    assert '"<td>" + run.run_number + "</td>"' not in html
    assert ' + (delta.pass_rate || "—") +' not in html
    assert '+= (metadata.runs_per_configuration' not in html
