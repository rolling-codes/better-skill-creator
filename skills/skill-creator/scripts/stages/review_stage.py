from __future__ import annotations

from scripts.compiler_context import CompilerContext
from scripts.file_policy import snapshot
from scripts.finding_types import Finding
from scripts.review_gate import analyze


class ReviewStage:
    """Runs the deterministic review gate (review_gate.analyze) in the pipeline.

    Emits error-severity findings (missing reports, undisposed high-severity
    findings, false-completion, missing review agents) into ctx.diagnostics. Those
    errors block packaging: the package_skill.py driver returns before PackageStage
    when any error diagnostic is present, and PackageStage.run() additionally
    fails closed on error diagnostics so a direct StageRegistry.run_all caller
    can't bypass the gate either.
    """
    name = "review"
    requires = {"skill_spec"}
    provides = {"diagnostics"}

    def run(self, ctx: CompilerContext) -> None:
        try:
            ctx.source_snapshot = snapshot(ctx.skill_path)
        except (OSError, ValueError) as exc:
            ctx.diagnostics.append(Finding("error", "unsafe-source", str(exc)))
        ctx.diagnostics.extend(analyze(ctx.skill_spec, release=True))
