"""The audit command must distinguish unavailable coverage from success."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("security_audit", Path(__file__).resolve().parents[1] / "security_audit.py")
assert spec is not None and spec.loader is not None
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_missing_suite_is_error(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "TESTS", tmp_path)
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    monkeypatch.setattr(audit, "run_process", lambda *a, **k: pytest.fail("must not launch"))
    report = audit.audit(["filesystem"])
    assert not report["passed"]
    assert report["vectors"][0]["status"] == "error"


@pytest.mark.parametrize("code,status", [(0, "passed"), (1, "failed"), (2, "error"), (5, "error")])
def test_subprocess_outcomes(monkeypatch, tmp_path, code, status):
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("PYTEST_PLUGINS", "untrusted_plugin")
    monkeypatch.setattr(audit, "TESTS", tmp_path)
    for name in audit.VECTORS["process"]:
        (tmp_path / name).touch()
    def run(command, prompt, **kwargs):
        assert isinstance(command, list)
        assert kwargs["env"]["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
        assert "PYTEST_ADDOPTS" not in kwargs["env"]
        assert "PYTEST_PLUGINS" not in kwargs["env"]
        Path(command[command.index("--junitxml") + 1]).write_text(
            '<testsuites><testsuite><testcase name="executed"/></testsuite></testsuites>', encoding="utf-8")
        return SimpleNamespace(returncode=code, timed_out=False, transport_error="", stdout="", stderr="")
    monkeypatch.setattr(audit, "run_process", run)
    report = audit.audit(["process"])
    assert report["vectors"][0]["status"] == status
    assert report["passed"] == (code == 0)


def test_timeout_is_error(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "TESTS", tmp_path)
    for name in audit.VECTORS["process"]:
        (tmp_path / name).touch()
    def run(command, prompt, **kwargs):
        return SimpleNamespace(returncode=None, timed_out=True, transport_error="", stdout="", stderr="")
    monkeypatch.setattr(audit, "run_process", run)
    report = audit.audit(["process"], 1)
    assert not report["passed"]
    assert report["vectors"][0]["status"] == "timeout"


@pytest.mark.parametrize("xml", [None, "<broken", "<unrelated/>",
    '<testsuite tests="10"/>', '<testsuite><testcase><skipped/></testcase></testsuite>',
    '<testsuite><testcase/><testcase><failure/></testcase></testsuite>',
    '<testsuite><testcase/><testcase><error/></testcase></testsuite>'])
def test_successful_exit_requires_actual_passing_cases(monkeypatch, tmp_path, xml):
    monkeypatch.setattr(audit, "TESTS", tmp_path)
    for name in audit.VECTORS["process"]:
        (tmp_path / name).touch()
    def run(command, prompt, **kwargs):
        if xml is not None:
            Path(command[command.index("--junitxml") + 1]).write_text(xml, encoding="utf-8")
        return SimpleNamespace(returncode=0, timed_out=False, transport_error="", stdout="", stderr="")
    monkeypatch.setattr(audit, "run_process", run)
    result = audit.audit(["process"])
    assert result["passed"] is False
    assert result["vectors"][0]["evidence_error"]


def test_counts_preserve_partial_platform_skips(tmp_path):
    path = tmp_path / "results.xml"
    path.write_text('<testsuite tests="999"><testcase/><testcase><skipped/></testcase></testsuite>', encoding="utf-8")
    assert audit.execution_counts(path) == {"passed": 1, "failed": 0, "errors": 0, "skipped": 1}


def test_default_inventory_includes_interpreter_and_study_regressions():
    assert "test_shell_python.py" in audit.VECTORS["portability"]
    assert "test_study_execution_fixes.py" in audit.VECTORS["improvement"]
    assert all((audit.TESTS / name).is_file() for files in audit.VECTORS.values() for name in files)
