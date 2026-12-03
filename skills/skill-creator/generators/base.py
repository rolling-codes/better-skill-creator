"""
Abstract Generator base class for the pluggable skill scaffolding system.

Each generator targets a specific skill archetype and produces a ready-to-use
skill directory with SKILL.md, skill.yaml, and archetype-specific stubs.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
import re
from typing import ClassVar

import yaml

from scripts.skill_ir import Skill


class Generator(ABC):
    """Base class for all skill generators."""

    archetypes: ClassVar[list[str]] = []

    @abstractmethod
    def scaffold(self, name: str, description: str, output_path: Path) -> Skill:
        """
        Create a new skill directory at output_path/name.
        Returns the loaded Skill IR for the newly created skill.
        """
        ...

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    def _write_skill_md(
        self,
        skill_dir: Path,
        name: str,
        description: str,
        allowed_tools: list[str],
        body: str = "",
        schema_version: int = 1,
    ) -> None:
        fm = {
            "name": name,
            "description": description,
            "metadata": {"schemaVersion": str(schema_version)},
        }
        if allowed_tools:
            fm["allowed-tools"] = allowed_tools
        fm_yaml = yaml.dump(fm, default_flow_style=False, allow_unicode=True, sort_keys=False).rstrip()
        content = f"---\n{fm_yaml}\n---\n{body}"
        (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")

    def _write_skill_yaml(
        self,
        skill_dir: Path,
        name: str,
        version: str = "0.1.0",
        dependencies: list[str] | None = None,
    ) -> None:
        data: dict = {
            "name": name,
            "version": version,
            "schemaVersion": 1,
        }
        if dependencies:
            data["dependencies"] = dependencies
        (skill_dir / "skill.yaml").write_text(
            yaml.dump(data, default_flow_style=False, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    def _prepare_directory(self, output_path: Path, name: str) -> Path:
        """Create one new, portable skill directory without overwriting caller files."""
        if (not isinstance(name, str) or len(name) > 64
                or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) is None):
            raise ValueError("Skill name must be lowercase kebab-case, at most 64 characters")
        reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                    *(f"lpt{i}" for i in range(1, 10))}
        if name in reserved:
            raise ValueError("Skill name is reserved on Windows")
        target = Path(output_path) / name
        target.mkdir(parents=True, exist_ok=False)
        return target

    def _write_trigger_proposals(self, skill_dir: Path, behavior_cases: list[dict]) -> None:
        """Write unreviewed examples outside the measured trigger-suite directories."""
        proposed = skill_dir / "tests" / "candidates"
        proposed.mkdir(parents=True, exist_ok=True)
        cases = [
            {"prompt": "TODO: a realistic positive request", "expected": True, "reviewed": False},
            {"prompt": "TODO: a realistic near-miss request", "expected": False, "reviewed": False},
        ]
        (proposed / "trigger_cases.yaml").write_text(
            "# Proposals only: review and move accepted cases to tests/should_trigger.yaml\n"
            "# or tests/should_not_trigger.yaml before measuring triggering.\n"
            + yaml.safe_dump(cases, sort_keys=False), encoding="utf-8")
        (proposed / "acceptance.yaml").write_text(
            "# Proposed behavioral acceptance cases; author fixtures and review assertions first.\n"
            + yaml.safe_dump(behavior_cases, sort_keys=False), encoding="utf-8")
