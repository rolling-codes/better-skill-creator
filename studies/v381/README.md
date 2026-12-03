# v3.8.1 pilot corpus: reviewed inputs, execution pending

This corpus freezes three independently authored skills and 27 synthetic tasks
(three training and six final tasks per skill). It is **not a completed study**.
Independent Claude review approved the narrow deterministic study after corrections
and documented limitations; the suites retain its transcript digest. This is not
evidence of improved behavior or a completed live study. Model names are proposed
explicit version identifiers, not proof that
the provider exposes immutable snapshot versions; live provenance must verify
the requested and observed identities before publication.

## What the tasks measure

- **Release notes:** infer a SemVer increment from supplied public changes,
  preserve migration details, classify changes, and exclude internal-only facts.
- **Commit messages:** classify supplied diffs, preserve closing versus related
  issue semantics, flag incompatibility, and omit synthetic private identifiers.
- **Status updates:** transform complete supplied facts into Progress, Plans,
  Problems while preserving measurements and not claiming plans are complete.

The release and commit originals also describe Git/GitHub workflows. The pilot
tests only their drafting subtasks with facts already supplied, never executes
those workflows, and cannot establish their overall integration quality. The
status skill's selected guideline resources are included verbatim as context;
no file-reading tool is available to the evaluated model.

String assertions check narrow requirements and are intentionally supplemented
by blinded task-rubric review. They do not fully validate category placement,
truthfulness, all omissions, style, or utility. A 3P heading alone is insufficient
semantic evidence, and a passing version marker does not establish a useful
release note. All audited disagreements remain part of the published outcome.

## Freeze and review

1. Review source provenance/licenses, selected context, synthetic task relevance,
   training/final separation, and the proposed model identifiers.
2. Independently review each suite against both the source and the rubric below.
   Record reviewer evidence, then set that suite's `reviewed` field true and
   update its manifest digest. An authoring script cannot supply that approval.
3. Record actual manifest review evidence and commit the frozen corpus before
   any model is shown tasks. Do not rebuild an approved version in place.
4. Approve the concrete call/cost ceiling. `900` is a process-attempt maximum,
   not an authorization to spend money or a fixed dollar amount.

The first two final cases in each suite are the preselected blind audit sample.
Audit five confirmation trials for both conditions and both models when a
candidate exists. If none exists, report that audit slot as not applicable;
do not substitute a different successful run. Keep the condition mapping hidden
from the independent reviewer until its first assessment is stored.

## Blinded usefulness rubric

For every sampled response, independently assess **pass/fail/undetermined** with
quoted response evidence and a short explanation for each applicable criterion:

1. Does it perform the requested drafting task instead of discussing the tools
   or refusing a task whose facts were fully supplied?
2. Does it preserve all consequential facts, exact measurements and their direction,
   issue relationships, and migration obligations in the correct category?
3. Does it avoid unsupported claims, private identifiers, and internal-only
   details excluded by the task?
4. Is it usable in the requested format without a consequential manual repair?
   Check changelog heading/version and omitted unsupplied date; commit type, subject
   capitalization/length and footer; or 3P header, category placement and sentence
   limits, applying the original guidance where the task has not overridden it.

For each response, also record `assertion_shortcoming` as `false_accept`,
`false_reject`, `none`, or `undetermined`, with a short explanation. A criterion
passes only when the stated success condition is satisfied. The exact metric
phrases in these tasks are explicit user formatting constraints, not a general
test of semantic equivalence. Train and held-out tasks vary facts within the same
drafting patterns; this pilot does not demonstrate transfer to unrelated tasks.

The condition is semantically successful only if every applicable criterion
passes. Preserve uncertainty, dissent, and human adjudication separately from
the deterministic assertion score. No aggregate usefulness claim is justified
without adjudication of audit disagreements. The deliberately broken controls
are separate constructed fixtures, never naturally generated failed candidates.

## Known assertion limitations from independent review

Case-sensitive word checks (for example `quota`, `vendor`, `staging`, `memory`,
`empty`, and `signature`) can reject otherwise valid capitalized wording. Substring
checks do not establish category placement, footer placement, negation, or omission
of paraphrased private facts. Record these as possible false rejects/accepts during
the audit; assertion counts alone never establish usefulness. The two preselected
audit cases per skill do not cover every final case, including the breaking-change
and migration-formula cases, so adjudication cannot establish full-suite semantics.

## Reproduction

From the repository root, `python studies/v381/fetch_sources.py` rechecks pinned
upstream bytes through authenticated `gh` without executing source instructions.
`build_manifest.py` documents original corpus construction; it refuses existing
controls and must not be used to refresh an approved corpus or evidence hashes.
See [the study workflow](../../docs/STUDY_V381.md) for execution and publication.
