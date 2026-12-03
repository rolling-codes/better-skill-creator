"""Shared scaffolding for specialties with explicit, unreviewed contracts."""
from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from generators.base import Generator
from scripts.skill_ir import Skill


class SpecialtyGenerator(Generator):
    """Build a deliberately incomplete, read-only specialty scaffold."""

    reference_name: ClassVar[str]
    reference_title: ClassVar[str]
    reference_body: ClassVar[str]
    workflow: ClassVar[str]
    behavior_cases: ClassVar[list[dict]]

    def scaffold(self, name: str, description: str, output_path: Path) -> Skill:
        """Create linked specialty resources and proposed tests without granting writes."""
        skill_dir = self._prepare_directory(output_path, name)
        reference = "references/" + self.reference_name
        (skill_dir / "references").mkdir()
        body = (
            "\n## Scaffold status\n\n"
            "INCOMPLETE: author the placeholders, review the proposed tests, and validate before use.\n"
            "No write, command execution, or external-system permission is pre-approved.\n\n"
            "## What it does\n\n<!-- Describe the specific outcome and audience. -->\n\n"
            "## When to use it\n\n<!-- List concrete activation requests. -->\n\n"
            "## When NOT to use it\n\n<!-- State near misses and boundaries. -->\n\n"
            "## How it works\n\n" + self.workflow + "\n\n"
            "## Verification\n\n"
            "Author fixtures for `tests/candidates/acceptance.yaml`; independently review assertions. "
            "Review `tests/candidates/trigger_cases.yaml`, then move approved cases to the measured test files. "
            "A proposal is not evidence of working behavior.\n\n"
            "## Reference files\n\n"
            f"- `{reference}` - {self.reference_title}.\n"
            "- `tests/candidates/trigger_cases.yaml` - unreviewed routing proposals.\n"
            "- `tests/candidates/acceptance.yaml` - unreviewed behavioral proposals.\n\n"
            "## Iron Law\n\n<!-- State the one outcome invariant. -->\n"
        )
        self._write_skill_md(skill_dir, name, description, ["Read", "Grep", "Glob"], body)
        self._write_skill_yaml(skill_dir, name, dependencies=[reference])
        (skill_dir / reference).write_text(self.reference_body, encoding="utf-8")
        self._write_trigger_proposals(skill_dir, self.behavior_cases)
        return Skill.from_path(skill_dir)
