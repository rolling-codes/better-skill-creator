"""Scaffold bounded multi-phase orchestration with explicit handoffs."""
from generators.specialty import SpecialtyGenerator


class WorkflowOrchestrationGenerator(SpecialtyGenerator):
    """Generate a workflow skill with entry, exit, failure, and output contracts."""

    archetypes = ["workflow-orchestration", "workflow", "orchestration", "pipeline"]
    reference_name = "phases.md"
    reference_title = "phase ordering, entry/exit conditions, stop rules, and final output"
    workflow = """1. Phase 1: gather inputs and validate the preconditions in `references/phases.md`.
2. Phase 2: execute authorized steps in order; preserve the named handoff artifacts.
3. Stop when a phase fails or permission is missing; do not mark downstream phases complete.
4. Phase 3: verify the final artifact against each exit condition and report remaining limitations.
5. Return the named output and a phase-by-phase evidence summary."""
    reference_body = """# Phases

## Phase 1: inputs and preconditions
<!-- Name required inputs, validation, authorization, and the entry/exit conditions. -->

## Phase 2: core operations
<!-- List ordered steps, handoff artifacts, retry bounds, and failure/rollback behavior. -->

## Phase 3: verification and output
<!-- Define the named final artifact, verifiers, and incomplete-status behavior. -->

## Verification
<!-- Cover successful sequencing, failed prerequisites, interruption, and denied operations. -->
"""
    behavior_cases = [
        {"scenario": "Successful pipeline", "assertions": ["Phases run in declared order", "Final artifact meets exit conditions"], "reviewed": False},
        {"scenario": "Failed prerequisite", "assertions": ["Dependent phase does not run", "Result remains incomplete"], "reviewed": False},
        {"scenario": "Missing permission or interruption", "assertions": ["Workflow stops at the boundary", "No false completion is reported"], "reviewed": False},
    ]
