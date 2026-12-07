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
