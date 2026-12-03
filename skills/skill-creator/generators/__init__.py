"""
Generator registry + CLI for pluggable skill scaffolding.

Usage:
  python -m generators --archetype python-skill --name my-skill --output ./skills/
  python -m generators --list
"""
from __future__ import annotations

import sys
import argparse
from pathlib import Path

from generators.base import Generator
from generators.code_review import CodeReviewGenerator
from generators.content_writing import ContentWritingGenerator
from generators.default import DefaultGenerator
from generators.python_skill import PythonSkillGenerator
from generators.research_skill import ResearchSkillGenerator
from generators.mcp_integration import MCPIntegrationGenerator
from generators.workflow_orchestration import WorkflowOrchestrationGenerator
from scripts.skill_ir import Skill


class GeneratorRegistry:
    def __init__(self) -> None:
        self._registry: dict[str, Generator] = {}
        self._default: Generator | None = None

    def register(self, generator: Generator, default: bool = False) -> None:
        for archetype in generator.archetypes:
            self._registry[archetype] = generator
        if default:
            self._default = generator

    def for_archetype(self, archetype: str) -> Generator:
        """Resolve an explicit archetype; a typo must never silently change its meaning."""
        if archetype in self._registry:
            return self._registry[archetype]
        raise ValueError(f"Unknown generator archetype: {archetype}")

    def list_archetypes(self) -> list[str]:
        return sorted(self._registry.keys())


registry = GeneratorRegistry()
registry.register(DefaultGenerator(), default=True)
registry.register(PythonSkillGenerator())
registry.register(ResearchSkillGenerator())
registry.register(MCPIntegrationGenerator())
registry.register(ContentWritingGenerator())
registry.register(CodeReviewGenerator())
registry.register(WorkflowOrchestrationGenerator())


def scaffold_from_spec(spec_path: Path, output_path: Path) -> Skill:
    """Scaffold the declared specialty from a complete specification, with no fallback."""
    from scripts.spec import SkillSpec

    source = Path(spec_path)
    source = source / 'spec.yaml' if source.is_dir() else source
    spec = SkillSpec.from_yaml(source)
    missing = spec.missing_fields()
    if missing:
        raise ValueError('Incomplete specification: ' + ', '.join(missing))
    generator = registry.for_archetype(spec.archetype)
    skill = generator.scaffold(spec.name, spec.purpose, Path(output_path))
    spec.write(skill.skill_path)
    return skill


def _main() -> int:
    """Dispatch the standalone scaffolding CLI with strict, actionable options."""
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--name')
    parser.add_argument('--archetype')
    parser.add_argument('--from-spec', type=Path)
    parser.add_argument('--output', type=Path, default=Path.cwd())
    args = parser.parse_args()
    if args.list:
        print("Available archetypes:")
        for a in registry.list_archetypes():
            print(f"  {a}")
        return 0

    try:
        if args.from_spec:
            if args.name or args.archetype:
                raise ValueError('--from-spec cannot be combined with --name or --archetype')
            skill = scaffold_from_spec(args.from_spec, args.output)
        else:
            if not args.name:
                raise ValueError('Supply --name or --from-spec')
            generator = registry.for_archetype(args.archetype or 'default')
            skill = generator.scaffold(
                name=args.name,
                description=f'TODO: describe what {args.name} does, when to trigger it, and what it does NOT cover.',
                output_path=args.output,
            )
    except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
        print(f'Could not scaffold skill: {exc}', file=sys.stderr)
        return 1
    print(f"Scaffolded '{skill.name}' at {skill.skill_path}; author placeholders and review tests before use.")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
