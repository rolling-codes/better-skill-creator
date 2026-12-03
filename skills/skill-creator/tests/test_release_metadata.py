"""Release metadata and the development-practices reference stay discoverable."""
import importlib.util
import json
from pathlib import Path
import re

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
SKILL_ROOT = ROOT / "skills" / "skill-creator"
spec = importlib.util.spec_from_file_location("bsc", ROOT / "bsc.py")
assert spec and spec.loader
bsc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsc)


def test_release_version_agrees_across_manifests_and_readme():
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    manifest = yaml.safe_load((SKILL_ROOT / "skill.yaml").read_text(encoding="utf-8"))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    badge = re.search(
        r"\[!\[Release candidate v([^\]]+)\]\(https://img\.shields\.io/badge/release_candidate-v([^-]+)-blue\.svg\)\]"
        r"\(CHANGELOG\.md#([^)]+)\)",
        readme,
    )

    assert badge is not None, "README must expose the release badge and release link"
    assert plugin["version"] == manifest["version"] == bsc.VERSION
    assert badge.groups()[:2] == (bsc.VERSION,) * 2
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = re.search(rf"^## \[{re.escape(bsc.VERSION)}\] - (\d{{4}}-\d{{2}}-\d{{2}})$", changelog, re.MULTILINE)
    assert heading is not None
    assert badge.group(3) == bsc.VERSION.replace(".", "") + "---" + heading.group(1)
    current = re.search(r"^Current version: v(\d+\.\d+\.\d+)\.", readme, re.MULTILINE)
    assert current is not None, "README must state the current version under Release notes"
    assert current.group(1) == bsc.VERSION


def test_version_flag_reports_release_without_creating_reports(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as exc:
        bsc.main(["--version"])

    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == bsc.VERSION + "\n"
    assert captured.err == ""
    assert list(tmp_path.iterdir()) == []


def test_development_practices_is_declared_and_linked_from_skill():
    reference = "references/development-practices.md"
    manifest = yaml.safe_load((SKILL_ROOT / "skill.yaml").read_text(encoding="utf-8"))
    skill_md = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    workflow, heading, reference_section = skill_md.partition("## Reference files")

    assert reference in manifest["dependencies"]
    assert (SKILL_ROOT / reference).read_text(encoding="utf-8").strip()
    assert heading, "SKILL.md must provide the reference index"
    assert f"`{reference}`" in workflow, "Development guidance must be reachable during design"
    assert f"`{reference}`" in reference_section


def test_top_changelog_release_matches_the_version():
    # Release guidance requires version metadata and changelog to move in lockstep,
    # or a tag can ship with release notes for the previous version.
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    top = re.search(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    assert top is not None, "CHANGELOG.md has no released version heading"
    assert top.group(1) == bsc.VERSION
