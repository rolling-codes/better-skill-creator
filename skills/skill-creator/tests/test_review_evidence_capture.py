"""Behavioral review reads share the bounded, link-free source boundary."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import file_policy, review_gate
from scripts.review import ReviewRecord
from scripts.skill_ir import Skill


@pytest.fixture
def evidence_skill(tmp_path: Path) -> Skill:
    root = tmp_path / "evidence-skill"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: evidence-skill\ndescription: Review saved evidence.\n---\nRead the evidence.\n",
        encoding="utf-8",
    )
    return Skill.from_path(root)


def valid_evidence(skill: Skill) -> bytes:
    return json.dumps({
        "provenance": {
            "skill_manifest_sha256": file_policy.behavior_manifest_digest(skill.skill_path),
            "transcript_sha256": "a" * 64,
            "transcript_integrity": {"complete": True, "issues": []},
        },
        "expectations": [{"text": "Saved artifact is correct", "verdict": "PASS"}],
        "summary": {"passed": 1, "failed": 0, "undetermined": 0, "total": 1, "verdict": "PASS"},
    }).encode("utf-8")


@pytest.mark.parametrize("location", ["root", "nested", "absolute"])
def test_valid_captured_evidence(evidence_skill: Skill, location: str) -> None:
    root = evidence_skill.skill_path
    parent = root / "evals" if location == "nested" else root
    parent.mkdir(exist_ok=True)
    path = parent / "behavior_evidence.json"
    path.write_bytes(valid_evidence(evidence_skill))
    relative = str(path) if location == "absolute" else path.relative_to(root).as_posix()
    rec = ReviewRecord(behavior_evidence_path=relative)
    assert review_gate._check_behavior_evidence(rec, evidence_skill) == []


def test_evidence_path_case_variation(evidence_skill: Skill) -> None:
    path = evidence_skill.skill_path / "behavior_evidence.json"
    path.write_bytes(valid_evidence(evidence_skill))
    rec = ReviewRecord(behavior_evidence_path="BEHAVIOR_EVIDENCE.JSON")
    findings = review_gate._check_behavior_evidence(rec, evidence_skill)
    if (evidence_skill.skill_path / rec.behavior_evidence_path).exists():
        assert findings == []
    else:
        assert [item.rule for item in findings] == ["review-evidence-missing"]


def test_case_lookup_uses_volume_identity_not_os_name(
    evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = evidence_skill.skill_path / "behavior_evidence.json"
    path.write_bytes(valid_evidence(evidence_skill))
    requested = evidence_skill.skill_path / "BEHAVIOR_EVIDENCE.JSON"
    real_samefile = os.path.samefile
    checked = []

    def volume_identity(left: Path, right: Path) -> bool:
        checked.append((left, right))
        if left == requested and right == path:
            return True
        return real_samefile(left, right)

    monkeypatch.setattr(os.path, "samefile", volume_identity)
    rec = ReviewRecord(behavior_evidence_path=requested.name)
    assert review_gate._check_behavior_evidence(rec, evidence_skill) == []
    assert (requested, path) in checked


def _link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlink creation unavailable: {exc}")


def _observe_evidence_opens(monkeypatch: pytest.MonkeyPatch, evidence: Path) -> list[object]:
    """Observe both pathname APIs without disabling descriptor-anchored traversal."""
    opened: list[object] = []
    real_path_open = Path.open
    real_os_open = os.open

    def observe_path_open(path: Path, *args, **kwargs):
        if path == evidence:
            opened.append(path)
        return real_path_open(path, *args, **kwargs)

    def observe_os_open(path, *args, **kwargs):
        # POSIX snapshot passes an entry basename plus dir_fd; Windows passes
        # the whole pathname. Both must remain observable by this regression.
        if Path(os.fsdecode(path)).name == evidence.name:
            opened.append(path)
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observe_path_open)
    monkeypatch.setattr(os, "open", observe_os_open)
    if real_os_open in os.supports_dir_fd:
        monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {observe_os_open})
    return opened


def test_contained_evidence_link_is_not_opened(evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch) -> None:
    root = evidence_skill.skill_path
    target = root / "actual.json"
    target.write_text("{}", encoding="utf-8")
    linked = root / "behavior_evidence.json"
    _link(linked, target)
    opened = _observe_evidence_opens(monkeypatch, linked)
    findings = review_gate._check_behavior_evidence(
        ReviewRecord(behavior_evidence_path=linked.name), evidence_skill,
    )
    assert any(item.severity == "error" for item in findings)
    assert opened == []


def test_swap_after_containment_is_not_opened(evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch) -> None:
    root = evidence_skill.skill_path
    path = root / "behavior_evidence.json"
    path.write_text("{}", encoding="utf-8")
    outside = root.parent / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    probe = root.parent / "link-probe"
    _link(probe, outside)
    probe.unlink()
    real_contained = review_gate.reference_contained
    opened = _observe_evidence_opens(monkeypatch, path)

    def swap_after_check(base: Path, reference: str) -> bool:
        contained = real_contained(base, reference)
        path.unlink()
        path.symlink_to(outside)
        return contained

    monkeypatch.setattr(review_gate, "reference_contained", swap_after_check)
    findings = review_gate._check_behavior_evidence(
        ReviewRecord(behavior_evidence_path=path.name), evidence_skill,
    )
    assert any(item.severity == "error" for item in findings)
    assert opened == []


def test_open_spy_observes_regular_snapshot_reads(evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch) -> None:
    path = evidence_skill.skill_path / "behavior_evidence.json"
    path.write_bytes(valid_evidence(evidence_skill))
    anchored_before = os.open in os.supports_dir_fd
    opened = _observe_evidence_opens(monkeypatch, path)
    assert (os.open in os.supports_dir_fd) == anchored_before
    findings = review_gate._check_behavior_evidence(
        ReviewRecord(behavior_evidence_path=path.name), evidence_skill,
    )
    assert findings == []
    assert opened


def test_evidence_over_snapshot_limit_is_rejected(evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch) -> None:
    path = evidence_skill.skill_path / "behavior_evidence.json"
    # Exercise the real snapshot bound without writing a 20 MiB fixture.
    monkeypatch.setattr(file_policy, "MAX_FILE_BYTES", 1024)
    path.write_bytes(b" " * 1025)
    findings = review_gate._check_behavior_evidence(
        ReviewRecord(behavior_evidence_path=path.name), evidence_skill,
    )
    assert any(item.rule == "review-evidence-unreadable" for item in findings)


def test_gate_uses_captured_bytes_after_live_file_changes(evidence_skill: Skill, monkeypatch: pytest.MonkeyPatch) -> None:
    root = evidence_skill.skill_path
    path = root / "behavior_evidence.json"
    path.write_bytes(valid_evidence(evidence_skill))
    files = file_policy.snapshot(root, review=True)
    path.write_text("malformed replacement", encoding="utf-8")
    # The source-bound digest is verified separately; isolate byte selection here.
    digest = json.loads(files[path.name].data)["provenance"]["skill_manifest_sha256"]
    monkeypatch.setattr(review_gate, "behavior_manifest_digest", lambda _: digest)
    assert review_gate._check_behavior_evidence(
        ReviewRecord(behavior_evidence_path=path.name), evidence_skill, files=files,
    ) == []
