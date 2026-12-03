# Inspect, improve, and learn

Run from the repository root. Reports and candidates use new directories under
`runs/`; choose a `--runs-dir` outside source/target skills. Originals remain intact.

## Read-only skill disassembly

```bash
python bsc.py inspect /path/to/skill
python bsc.py inspect /path/to/example.skill
```

The external profile accepts ordinary skills without toolkit manifests/reviews;
`--profile toolkit` checks those additional contracts. Reports inventory declared
purpose, tools, resources and tests, then identify evidence-labeled strengths,
gaps and recommendations. Observations, inferred intent/structural scores, and
untested behavior remain separate. Scores cannot establish task correctness.
Input instructions/scripts stay inert; archives undergo bounded path/link/duplicate
checks before capture. Clone open-source repositories locally before inspection.

## Isolated improvement

```bash
python bsc.py improve /path/to/skill --suite /path/to/acceptance.json
python bsc.py improve /path/to/skill --suite /path/to/acceptance.json --live --model sonnet
```

Preview first. Defaults are three iterations and 100 charged model process
invocations shared by generation/evaluation. Explicit provider credentials and
existing isolation rules apply; interactive login profiles are not forwarded.

Missing acceptance tests produce proposals requiring human or independent Claude
review. Freeze the oracle before optimization. The [runtime reference](../skills/skill-creator/references/inspection-and-improvement.md)
documents the complete reviewed-suite format, training/final splits, selected
context and editable paths. Assertions support exact text, contains and
not-contains; every case needs positive evidence. Each condition receives three
valid trials per case. Selection uses training outcomes, then the final holdout
is evaluated once. A protected regression rejects the candidate.

This runner evaluates tool-free text outputs. It does not execute unfamiliar
scripts or verify remote integrations; tool-dependent cases require a restricted
runner and are rejected here. Only selected context enters model prompts; results
must not be generalized beyond it. The frozen oracle, review and package manifest
cannot be edited by a proposal. Diffs, identities and keep/revert evidence remain
available for review; the original is never automatically replaced.

## Learning techniques and specialty generation

```bash
python bsc.py learn /path/to/source --gap /path/to/gap.json --target .
python bsc.py learn /path/to/source --gap /path/to/gap.json --target . --suite /path/to/acceptance.json --live --model sonnet
python bsc.py new my-reviewer --archetype code-review
python bsc.py new --from-spec /path/to/spec.yaml
```

The gap requires nonempty `id`, `description` and `criterion`, plus optional
`source_url` provenance. A framework repository target resolves to its toolkit
skill. Learning records declared license and pending technique hypotheses; it
does not authenticate the license or copy source content. Offline findings are
structural hints with untested relevance. With `--live`, one budgeted tool-free
model invocation studies bounded source passages and emits gap-relevant technique
summaries with validated file/line citations. Unknown license leaves
adoption pending. With a declared license and reviewed suite, hypotheses inform
isolated generation only, never the final task evaluator or oracle policy.
Review evidence, attribution and final diffs before adopting any change.

Other specialties are `mcp-integration`, `content-writing`, and
`workflow-orchestration`; default/Python/research generators remain supported.
Unknown explicit archetypes fail without fallback. Templates are incomplete until
authored; proposed tests stay outside measured suites and read-only tool defaults
do not grant integration writes. See [release verification](RELEASE_VERIFICATION.md).
