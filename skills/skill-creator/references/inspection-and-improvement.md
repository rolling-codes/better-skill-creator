# Skill disassembly and measured improvement

Use these modes when studying an existing skill, improving its full instructions,
or learning an external technique. Trigger-description optimization remains a
separate workflow in `references/description-optimization.md`.

## Read-only inspection

From the repository root, run `python bsc.py inspect <skill-path>`. Input can be a
local directory or `.skill` ZIP. The capture layer reads bounded regular files,
rejects unsafe archive entries and links, and analyzes only a private snapshot.
Target instructions and scripts are never executed. Open-source repositories must
be cloned locally first. External skills need a valid SKILL.md, not this toolkit's
review record or manifests; `--profile toolkit` explicitly checks those contracts.

JSON and Markdown reports separate observed structure, inferred intent and
heuristic scores, and untested behavior. Strengths and gaps include evidence paths.
No static score establishes that a skill works correctly or is superior. Credential
patterns and diagnostic paths are redacted; detection remains finite.

## Isolated whole-skill improvement

`python bsc.py improve <skill-path> --suite <acceptance.json>` previews by default.
Add `--live` only after reading the estimate. Defaults are three iterations and
100 charged model invocations, shared across generation and evaluation. This is a
process-attempt budget, not a fixed dollar cost. Live calls require explicitly
supplied provider credentials under the existing isolation policy.

The suite is reviewed before optimization, with this minimum shape:

```json
{
  "schema_version": 1,
  "reviewed": true,
  "review": {"by": "human", "evidence": "reviewed-case-record"},
  "context_sufficient": true,
  "context_files": ["SKILL.md"],
  "editable_files": ["SKILL.md"],
  "objective": {"name": "Produce the requested heading", "kind": "behavior"},
  "cases": [
    {"id": "train-1", "split": "train", "prompt": "Summarize this example.",
     "assertions": [{"kind": "contains", "value": "Summary"}]},
    {"id": "final-1", "split": "final", "prompt": "Summarize another example.",
     "assertions": [{"kind": "contains", "value": "Summary"}]}
  ]
}
```

An independent Claude review can use `by: "claude"`; record actual evidence rather
than marking the generator's own tests reviewed. A missing suite produces proposed
tests that remain pending review. Assertions support `contains`, `not_contains`,
and `exact_text`; each case needs positive evidence. All cases are protected.

Only reviewed context files enter model prompts (32 files/256 KiB maximum).
Editable files must be selected context. Frozen tests, evals, reviews and package
manifests cannot be edited by a proposal. Each condition gets three valid trials
per case. Generation sees training feedback, never final cases or oracle values.
Select against training evidence and evaluate the final holdout once after selection.
Keep only measured gains without per-case regression or new static errors.

The runner measures tool-free text outputs. It does not execute supplied scripts
or verify external integrations; tool-dependent tasks require a restricted runner
and are rejected here. It records the evaluated context so narrower evidence cannot
be presented as full integration success. Original inputs remain unchanged.
Candidate diffs, identities and keep/revert decisions are retained for review.
Infrastructure failures and exhausted budgets remain incomplete, never passes.

## Learn a technique

`python bsc.py learn <source> --gap <gap.json> --target <target>` studies a local
source against a named gap. The gap requires `id`, `description`, and `criterion`;
an optional `source_url` records provenance without fetching anything. The target
can be a skill root or the framework repository (resolved to its toolkit skill).

Offline learning produces structural hints with untested relevance. `--live` adds
one budgeted extraction from bounded source passages; summarized techniques must
explain relevance to the gap and cite valid source file/line ranges. Extraction and
candidate improvement share the invocation cap. Learning produces pending
hypotheses and adoption criteria. A declared source
license is recorded without claiming it has been independently verified. Unknown
license or absent measurement leaves adoption pending. Supplying `--suite` connects
a licensed-source study to the isolated target improvement workflow; `--live` is
still required for calls. Do not copy source prose, scripts, or assets. Record
adopt/adapt/reject only after reviewing the technique, evidence and final diff.

## Reproducible multi-skill studies

`python -m scripts.improvement_study --help` exposes a separate opt-in study
workflow (`prepare`, `run`, `report`, `verify`); it is not a `bsc.py` subcommand.
Freeze externally authored sources, licenses, reviewed cases, model identifiers,
and an invocation allowance before live execution. Study captures are explicitly
enabled and must pass credential checks before publication. Ordinary improvement
runs remain hash-only.

Fresh held-out confirmation compares the selected candidate with the original;
report per-case outcomes, negative results, incomplete executions, and deliberately
regressing controls separately. Assertions measure reviewed output contracts,
not arbitrary integration correctness. A blinded audit does not become a claim of
usefulness without recorded human adjudication. The repository's
`docs/STUDY_V381.md` describes the pilot and live-budget approval checkpoint.

## Release verification

Changes to this runtime require genuine fresh source-bound independent review.
The framework release also requires separate Codex and Claude executions of the
full acceptance matrix. Both verify the same candidate and canonical archive;
retained receipts establish auditable local provenance, not cryptographic identity.
