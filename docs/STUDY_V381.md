# v3.8.1 evidence-first improvement study

The framework can test more than the project has demonstrated publicly. This
patch prepares a small reproducible pilot of the existing text-only improvement
loop; it does not add a general code-review judge or an external-action runner.

The [frozen corpus](../studies/v381/README.md) contains three skills from distinct
organizations, with pinned commits, source digests, license copies, three train
and six held-out tasks each. Original bytes remain intact. The scope is supplied-
fact drafting: release notes, commit messages, and 3P status updates. Tool actions
described by the upstream skills are outside the measured scope.

Frozen inputs use `content-and-executable-v1` identity: literal filenames and
bytes plus executable intent, with ordinary text modes normalized to 0644. This
avoids treating Windows write bits as different source content from Linux. Actual
within-run source and candidate verification still binds full captured modes.

## Execution and evidence

Run the study module from `skills/skill-creator/`:

```bash
python -m scripts.improvement_study prepare ../../studies/v381/manifest.json --output ../../runs/v381-plan
```

Preparation makes no model calls. The corpus records independent conditional
Claude approval for the corrected narrow assertions; review its known limitations.
Resolve provider
model identities, and the concrete cost estimate before live execution. A proposed
model version is not observed provenance. The live run must record both for every
charged invocation; absent or mismatched identity leaves that comparison incomplete.
Follow `python -m scripts.improvement_study --help` for live approval and evidence
commands; a preview is not permission to spend.

## Proposed allowance, not spending approval

The selected UTF-8 context sizes are 20,211 bytes for release notes, 1,865 bytes
for commit messages, and 11,048 bytes for status updates. Dividing by four gives
rough context estimates of 5,053, 467, and 2,762 tokens respectively; these are
planning heuristics, not tokenizer measurements. Prompts, task text, generated
edits, response tokens, caches, and provider-internal behavior add to those sizes.

The maximum schedule is 390 optimization calls, 360 confirmation calls, and 108
control calls: 858 calls before blinded review. The core allowance reserves 42 of
the 900 attempts for external audit accounting; this implementation accepts one
independent CLI audit session covering all exported examples and reconciles its
original telemetry with the core ledger. No unrecorded identity probes or retries
are permitted. Each row exports up to 20 responses (two cases, five trials, two
conditions). Missing candidates leave candidate slots not applicable; original
responses still require audit rather than being replaced with a different success.

**Proposed spending ceiling: USD 25, requiring explicit approval.** The runner
forwards the remaining core allowance to Claude Code's `--max-budget-usd`.
This is a best-effort stop: an in-flight CLI call can exceed it, and receipt
checks detect spend only after it is incurred. The runner does not provision or
verify a hard ceiling. Before starting either the core run or the external
audit, the operator must verify an independent provider-side control that
enforces the combined ceiling, or establish and reserve a defensible maximum
overage for both phases within that ceiling. Record the control and its
verification or the overage calculation with the approval. If neither is
available, do not run live. No provider calls are authorized by this document.

As a planning example, 429 calls per model at 15,000 input and 1,000 output tokens
per call imply about USD 18.02 before the reserved audit allowance, cache effects,
and deviations from those assumptions. This uses Sonnet 5.5 USD 2/10 and Haiku
5.5 USD 0.10/0.50 per million input/output tokens, checked against the
[provider pricing](https://platform.claude.com/docs/en/about-claude/pricing) on
2026-12-03. This is not a token measurement or a cost guarantee. A proposed USD 3
audit reserve leaves USD 22 for core execution under the USD 25 ceiling. Refresh
the estimate when freezing the actual run; the budget stops on unknown charges
or exhaustion, and the provider/CLI may still overshoot within an active call.

## Approval, execution, and blind audit records

After committing the reviewed source, prepare a fresh plan directory. Retain the
user's actual approval in a separate UTF-8 JSON file; do not manufacture it:

```json
{
  "approved": true,
  "approval_id": "<unique 32-character lowercase hexadecimal ID>",
  "manifest_sha256": "<from prepared.json>",
  "approved_usd": 25,
  "audit_reserved_usd": 3,
  "estimated_max_calls": 900,
  "estimated_cost_usd": 21.02,
  "pricing_source": "<dated pricing and token assumptions>",
  "approved_by": "<actual user>",
  "approved_at": "<actual approval timestamp>",
  "evidence": "<retained approval reference>",
  "spending_control_evidence": "<verified combined provider limit or maximum overage and dispatch limits>"
}
```

```bash
python -m scripts.improvement_study run ../../runs/v381-plan --live --approval ../../runs/v381-approval.json --output ../../runs/v381-study
python -m scripts.improvement_study report ../../runs/v381-study
python -m scripts.improvement_study verify ../../runs/v381-study
```

All preparations under the operator account share the approval claim ledger at
`~/.bsc/study-approval-claims/`. Use the same account and ledger for every attempt
and for replay; the ledger is local and does not coordinate independent hosts
or accounts. Keep its winning claim alongside the preparation reservation and
execution evidence. An unsuccessful CLI version check does not claim approval.
Once claimed, a failed attempt stays recorded; another run needs a separately
frozen study version and fresh authorization.
Use explicitly configured provider credentials; interactive test-session login is
not forwarded into evaluation children.

Give the independent Claude reviewer only the shuffled `audit-inputs.json` files,
their hashes, and each row's `audit-responses/<example-id>.txt` files. The
index includes a rubric and a digest for each response. The runner bounds each
response and checks the worst-case index size before paid execution. Keep `private-audit-mapping.json`, scores,
conditions, and prior conclusions hidden until the first report is preserved.
The reviewer returns JSON with `schema_version: 1`, `reviewer: {kind: "claude",
model: "<explicit ID>"}`, `blinded: true`, `condition_labels_seen: false`,
`audit_inputs` mapping relative export paths to SHA-256, and `findings` for every
example ID. Each finding has four numbered criteria with `pass`, `fail`, or
`undetermined` verdicts and verbatim response evidence, plus `assertion_shortcoming`
with a `kind` (`false_accept`, `false_reject`, `none`, or `undetermined`) and rationale.
The reviewer should flag potential oracle limitations from the task requirements;
reconcile those observations with hidden assertion scores after unblinding.
An empty measured response may use an empty quote for `fail` or `undetermined`;
it can never supply positive evidence for `pass`.

Retain the original successful CLI JSON transcript, then add its digest as
`transcript_sha256` to the extracted independent report. Record its requested and
observed models, `effort: "medium"`, actual `cost_usd`, and transcript digest in
an audit ledger's `calls` array. Apply the same independently verified spending
control to the external session, keeping its allowance within the combined
ceiling. Import checks actual telemetry against the combined ceiling.

```bash
python -m scripts.improvement_study report ../../runs/v381-study --audit-review ../../runs/audit-review.json --claude-transcript ../../runs/audit-session.json --audit-receipts ../../runs/audit-receipts.json
python -m scripts.improvement_study report ../../runs/v381-study --human-adjudication ../../runs/human-adjudication.json
```

Human adjudication is a separate JSON record with `schema_version: 1`, `kind:
"human"`, actual `by`, the preserved `review_sha256`, and findings for every
example in the same criterion format. Changed verdicts require a rationale.
Imports preserve the initial assessment; they cannot overwrite it after labels
are revealed. Unresolved judgments keep semantic verification incomplete.
An independent reviewer may finish an assessment with `undetermined` verdicts;
those uncertainties remain visible and can be resolved through the separate human
record. Human uncertainty still blocks adjudication completion and publication.

Receipts bind original absolute prepared/candidate locations as well as hashes.
Retained-evidence replay currently requires those original locations and the same
clean framework commit. Reproduce a new experiment elsewhere with `prepare` and
`run` from the pinned manifest; do not rewrite receipt paths or hashes to make an
old run appear portable. Public evidence must state this replay limitation and
include its frozen inputs. A cross-platform relocation adapter is not included.

The planned six skill/model combinations use the existing three-trial optimization
with at most two iterations. A selected candidate is frozen, then independently
compared with the original over five fresh trials per held-out case. Generation
never sees those final cases or confirmation feedback. Per-case declines reject
a candidate even if aggregate success increases. Confirmation without held-out
gain is not demonstrated improvement.

Constructed regressions receive three trials per final case on both models. Their
rejection tests the guard, not the framework's ability to discover naturally poor
edits. Publish original/candidate results, no-improvement decisions, constructed
controls, incomplete runs, and costs separately. Never drop a failed scheduled
combination or retry it invisibly.

## Interpret the result conservatively

Publish per-case counts and totals without treating repetitions as independent
skills or claiming significance from three selected skills. Exact assertions
measure only frozen constraints; independent blinded review of the preselected
sample assesses consequential facts and usefulness. Preserve human adjudication
and unresolved disagreement. The historical 40-case trigger snapshot remains
separate, exploratory, and incomplete; this pilot does not repair or extend it.

Release v3.8.1 only after the study is complete and auditable, controls are handled
correctly, genuine source-bound review passes, both Codex and separate authenticated
Claude acceptance runs pass, the four-environment CI matrix passes, and canonical
release archives verify. Negative study outcomes may be published honestly; missing
auth, identity, license permission, approval, or execution cannot be advertised as
a completed study. Preserve the published v3.8.0 tag and assets.
