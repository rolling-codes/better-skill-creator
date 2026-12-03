# Project decisions

Updated 13 November 2026. This record explains decisions behind the eval workflow, its CI checks, and the supporting documentation. See the [user guide](docs/USER_GUIDE.md) for usage and the [changelog](CHANGELOG.md) for release history.

## 1. Keep proposed test labels outside the measured suite

**Decision:** Generate adjacent-skill near misses into `tests/candidates/`, then require explicit review before promotion into `tests/generated/`.

**Alternative considered:** Insert automatically generated negative cases directly into trigger evaluations.

**Reason:** Related skill descriptions can overlap. Deterministically combining them does not prove that the target should stay inactive. Treating a proposed negative as truth could reward undertriggering and train the optimizer against incorrect labels.

**Consequence:** The workflow needs a human or independently justified label review. Each case requires `reviewed: true` and an explicit boolean label. Model-assisted semantic verification remains planned rather than implied by this feature.

**Evidence:** `generate_tests.py`, `tests_loader.py`, and the near-miss promotion regression tests.

## 2. Reject a promotion that has nothing new to write

**Decision:** After deduplication against the included suite, raise `TestCaseError` when the accepted set is empty, before opening the destination file.

**Alternative considered:** Write an empty YAML list and return success, or treat the operation as an ordinary successful no-op.

**Reason:** The operation promises to promote cases. Writing an empty file could occupy a new destination or, with replacement enabled, erase earlier promoted cases. Reporting success would conceal the absence of new coverage.

**Consequence:** Callers receive an actionable failure and existing output stays intact. Regression coverage checks both preservation and CLI failure without a success message. Intentional replacement of a nonempty accepted set still requires the explicit replacement flag.

## 3. Preserve separate model comparisons

**Decision:** Align front-end baselines by exact requested model identifier and report comparisons per model.

**Alternatives considered:** Pool all model results into one score, equate aliases to full model IDs, or accept a configured default as an explicit identity.

**Reason:** A pooled score can hide a regression on one model behind a gain on another. Alias resolution can change across runs, and an unnamed configured default does not establish what executed. Reproducibility needs a visible identity contract.

**Consequence:** Missing models and identity mismatches remain visible. Aliases are supported but carry reproducibility warnings; pinned IDs are stronger evidence. Legacy raw-pair comparisons retain their permissive contract and warnings to avoid silently breaking older saved results.

## 4. Validate baseline provenance before live dispatch

**Decision:** Validate metrics, query/label consistency, overlap, skill/model compatibility, execution completeness, and known trigger thresholds before spending live calls on an incompatible baseline.

**Alternative considered:** Run the candidate first and discover comparison problems afterward, or calculate a delta from whatever fields are available.

**Reason:** Invalid measurements do not become comparable because a new candidate was evaluated. Preflight avoids unnecessary calls and prevents incomplete execution from appearing to be a clean negative result or improvement.

**Consequence:** Incompatible inputs fail early. Missing legacy threshold metadata warns rather than inventing a value; known mismatches block comparison. Valid regressions remain valid comparison outcomes. Sample sufficiency fields do not claim a statistical significance test.

## 5. Check CLI capability without using an authenticated model call

**Decision:** Have doctor inspect installed help declarations for required evaluation flags and report transport, timeout, and launch failures explicitly.

**Alternatives considered:** Infer support from a hard-coded version number, accept any prose mentioning a flag, or make a live model call as part of doctor.

**Reason:** Installed distributions and CLI layouts can differ. Declared options are more direct compatibility evidence than a guessed version table, while a live model call would turn a prerequisite check into a metered operation requiring account readiness.

**Consequence:** Doctor can diagnose interface compatibility without spending model budget. It cannot establish authentication, credit, quota, model availability, or successful live evaluation. The runtime-contract reference preserves those evidence boundaries.

## 6. Use a small bounded canary

**Decision:** Run separate Haiku and Sonnet canaries on scheduled/release workflows, with four shared cases and a control per model, five calls each, and explicit skip/failure reports.

**Alternative considered:** Run a broad repeated benchmark across every tier on every PR, or describe the small canary as a comprehensive benchmark.

**Reason:** A canary should catch discovery/runtime failures with a predictable allowance. Broad performance comparisons need more tasks, repetitions, behavioral evidence, and authorization than this small compatibility check provides.

**Consequence:** The canary is affordable and bounded but supports a narrow conclusion. Ordinary PR CI does not make authenticated live calls. Broader benchmarking remains separately scoped work.

## 7. Repair stale review evidence through actual independent review

**Decision:** Obtain fresh outcome, scope, architecture, practices, and completion reports, then bind the record to the current source and rerun the gate.

**Alternatives considered:** Remove the failing live-review assertion, weaken the gate, record a skip for the substantial feature work, or refresh hashes while keeping old approvals.

**Reason:** CI correctly detected that source changed after review. Bypassing that failure would defeat the source-binding invariant and imply that reviewers examined bytes they had not reviewed.

**Consequence:** The gate continues to reject stale evidence. The repaired commit `8f4bb8c` matched all 141 manifest entries and passed the hosted Ubuntu/Windows workflow. Future covered-source changes still require an appropriate renewed review; this repair does not grant approval to later code.

**Evidence:** `review.yaml` and [CI run 40095839453](https://github.com/rolling-codes/better-skill-creator/actions/runs/40095839453). Hashes detect source drift but do not independently authenticate reviewer identity.

## 8. Correct local test conditions instead of changing product behavior

**Decision:** Use an isolated pytest temporary directory and select the Python 3.12 interpreter for local Git Bash checks; report the unavailable symlink privilege separately.

**Alternative considered:** Change unrelated hook/runtime code to satisfy a machine selecting Python 3.15 without PyYAML, or weaken tests to conceal the local restrictions.

**Reason:** The failures had distinct environment causes: inaccessible earlier test directories, a shell interpreter different from the installed supported test environment, and a missing Windows privilege. These did not establish product defects.

**Consequence:** Local evidence is reported with its conditions—928 passed, 28 skipped, one privilege-dependent deselection. Hosted CI separately ran and passed both platform jobs. No general full-suite claim is inferred from a filtered local run.

## 9. Keep implementation in the engine and use the front-end as orchestration

**Decision:** Keep substantive evaluation, comparison, analysis, and packaging logic under `skills/skill-creator/scripts/`; let `bsc.py` dispatch and serialize results.

**Alternative considered:** Duplicate rules in the human-facing CLI or describe engine-only commands as interchangeable front-end options.

**Reason:** One implementation prevents drift between conversational workflows, engine invocations, and the front-end. The actual command contracts differ: for example, front-end packaging protects source through a temporary copy, whereas direct engine packaging can repair in place.

**Consequence:** New logic should extend the engine first and add focused orchestration as needed. Documentation must name the correct working directory and command-specific flags. Existing abstractions do not imply that all possible model-backed stages are implemented.

## 10. Publish complete repository docs with distinct responsibilities

**Decision:** Maintain a full `docs/USER_GUIDE.md`, a focused `docs/WHATS_NEW.md`, the root release ledger, and this rationale record. Link the documents from README/setup and describe v3.7.0 as released only after its tag and GitHub release exist.

**Alternatives considered:** Leave a large draft beside the chat, label branch features as shipped before publication, or overwrite all historical component notes to make them look current.

**Reason:** Users need a stable usage reference, a short explanation of recent changes, and an honest distinction between released and branch-only behavior. Historical records are useful evidence but disagree on dates, model advice, and coverage; rewriting them would erase that context.

**Consequence:** The root changelog is the maintained ledger; shorter component histories remain historical. The v3.7.0 release is dated 24 October 2026, and its docs now distinguish released features from follow-up work. Current behavior is checked against source. Setup uses Python 3.12+ and Git's resolved hook installer. Time-sensitive model claims are framed by their evidence rather than repeated as permanent facts.

## 11. Keep explanatory docs outside the runtime skill tree

**Decision:** Store the guide and change overview under repository-level `docs/`, and rationale in repository-level `decisions.md`.

**Alternative considered:** Put the full human manual under the skill's runtime references and change its dependency links solely to distribute these repository docs.

**Reason:** The manual explains the product to humans and maintainers. It is not an extra workflow resource the model needs to load on every skill-authoring task. Moving it into the skill would expand its package/context surface and invalidate the current source-bound review.

**Consequence:** The existing runtime review can remain current during these repository documentation edits. If a future task adds runtime guidance inside the skill, it must update resource wiring and review evidence as appropriate; this placement is not an exemption for actual skill-source changes.

## 12. Maintain matching agent context

**Decision:** Keep `AGENTS.md` and `CLAUDE.md` synchronized in the active Git checkout and add the same dated work context to the enclosing local workspace's guidance pair.

**Alternative considered:** Record the work only in this conversation or update one agent's instruction file while leaving the other stale.

**Reason:** Future sessions need the actual target runtime, verified repair state, documentation map, and invariants without reconstructing the conversation. The enclosing workspace is not itself the Git checkout, so agents also need an explicit instruction to verify their working directory.

**Consequence:** Shared maintainer instructions are mirrored. They describe evidence at a known commit, not an evergreen claim that CI passes. They retain the distinction between local files and external publication; completing documentation does not itself authorize a new release or deployment.

## 13. Keep paid PR smoke an explicit maintainer decision

**Decision.** Allow a write-authorized maintainer to request smoke for an exact commit on an open same-repository PR. Run the four trusted Haiku cases and discovery control from a workflow on `main` with a five-call cap.

**Alternatives.** Run smoke automatically for eligible PRs or rely on the scheduled and release canary alone.

**Reason.** Maintainers can investigate trigger changes before merge when the evidence is worth the cost. Binding the run to a commit preserves traceability, and using trusted workflow code keeps the credential away from PR code.

**Consequence.** Automatic PR checks make zero model calls. Paid smoke requires the protected `pr-smoke` environment and explicit enablement. Release drift reporting compares inputs offline.

**Evidence.** The [manual workflow](.github/workflows/smoke-live.yml), [setup guide](.github/manual-pr-smoke.md), and [offline safety tests](tests/test_smoke_live.py) cover authorization, stale commits, and the call cap.

## 14. Omit an unmeasured benchmark delta instead of reporting a fabricated zero

**Decision:** In `aggregate_benchmark.aggregate_results`, emit a `delta` entry for a metric only when both configurations measured it (`n > 0`); otherwise omit the key.

**Alternative considered:** Keep the previous `primary.get(metric, {}).get("mean", 0) - baseline…(…, 0)` computation, which always produced a formatted number.

**Reason:** The rest of the aggregator is careful to distinguish a real measured zero (`n > 0`, `mean == 0`) from "not measured" (`n == 0`). The delta computation ignored `n`, so a metric measured in neither config — or a single-config run with no baseline — reported a confident `+0.00`/`+0`. That is a made-up default presented as a measurement, the same failure class the not-measured instrumentation exists to prevent.

**Consequence:** `benchmark.json`'s `delta` object now carries only the metrics with a real comparison. A genuinely measured, equal metric still reports `+0.00`. The markdown report and the viewer summary render a stat with `n == 0` as "—", and a missing time delta does not gain an "s" suffix. This narrows the `delta` schema from always-three-keys to present-only-when-measured.

**Evidence:** `aggregate_benchmark.py` `aggregate_results` and `generate_markdown`, `eval-viewer/viewer.html` `fmtStat`, and `test_aggregate_benchmark.py::test_unmeasured_metrics_report_no_fabricated_delta` / `::test_measured_equal_metric_keeps_zero_delta`.

## 15. Run the pairing guard for authoring plans, not for every plain aggregation

**Decision:** Keep `validate_benchmark_pairing` on the authoring-plan path. `validate_authoring_plan` calls it, and `generate_benchmark` runs that check when `--authoring-plan` is set. A plain aggregation still does not call the guard.

**Alternative considered:** Call the guard from every `aggregate_benchmark` invocation and fold its errors into the exit code.

**Reason:** Paired authoring already rejects mismatched comparisons before a benchmark is written. Wiring the guard into every plain aggregation would change the CLI's exit behavior for existing benchmark directories that are not authoring plans. That contract change stays a separate decision.

**Consequence:** Callers who aggregate without an authoring plan used to invoke `validate_benchmark_pairing` themselves. That split is superseded for report generation: a plain comparison with two or more conditions now runs the guard inside `generate_benchmark` and refuses to write reports when it returns errors. A single-condition summary still does not. Authoring plans still go through `validate_authoring_plan`.

**Evidence:** `aggregate_benchmark.py` (`validate_benchmark_pairing`, `validate_authoring_plan`, `generate_benchmark`, `main`), `references/benchmark-methodology.md` item 3, and `test_aggregate_benchmark.py::test_cli_rejects_unpaired_benchmarks_without_overwriting_reports`.

## Maintaining this record

Add a decision when the alternatives change behavior, compatibility, evidence quality, authorization, or maintenance cost. Include the choice, credible alternatives, reason, consequences, and relevant evidence. If a decision changes, mark it superseded and explain the new choice rather than silently rewriting history. Routine formatting and typo edits do not need individual entries.

## Budget paired authoring before dispatch

**Decision.** Count executions and worst-case grading for the optional ceiling. Report a separate projection from reviewed verifier coverage. Use exact UTF-8 line checks for objective text requirements.

**Reason.** The projection can fall short when outputs are missing or unreadable. The worst-case count leaves room to grade residual assertions while keeping both executions. Exact line matching can check structural requirements such as a required heading.

**Evidence.** Offline paired replay fixtures preserve assertion outcomes and benchmark deltas. A fully covered pair projects two execution dispatches and zero grader dispatches. These tests measure dispatch decisions with fixtures.

## A recorded review skip waives the reviewer-agent file check

**Decision.** When `review.yaml` records `activation.required: false` with a reason, `review_gate` no longer requires `agents/*.md` in the skill under review. The reason, source binding, and staleness checks still run. A skip without a reason, a required review, and a malformed record keep the agent check. `review.yaml` is parsed once.

**Alternatives.** Ship copies of the toolkit's reviewer agents in every skill, which adds files no review will use. Waive the check for any `activation.required: false`, which lets a half-written record pass quietly; independent review rejected that.

**Reason.** The agent files are instructions for running a review. With no review there is nothing to run, and recording the skip made a passing skill fail. The review-agent-unwired warning is dropped under a skip for the same reason.

**Evidence.** Regression tests in `skills/skill-creator/tests/test_open_issues.py` cover a valid skip, a skip without a reason, a stale skip, a malformed record, and `scripts.validate` end to end. Reported by @chaser940428-pixel.

## Slash-command skip uses a strict pattern, not component count

**Decision.** In `_iter_referenced_paths`, skip a backtick-quoted absolute path only when it matches `^/[a-z][a-z0-9-]*$`. The previous `len(components) <= 1` guard also skipped `/..` and `/%2e%2e` (single non-empty component after splitting), which are path-traversal attempts, not Claude Code slash commands.

**Alternatives.** Keep the component-count guard and add a separate `..` check before it. That adds a second condition whose interaction is easy to get wrong.

**Reason.** The strict regex makes the intent unambiguous: only paths that look like Claude Code slash commands are permitted. Everything else, including encoded traversal, falls through to the absolute-path and parent-segment checks.

**Evidence.** `test_slash_traversal_not_skipped_as_slash_command` covers `/..` and `/%2e%2e`. Reported in PR #135 review by cursor[bot].

## Protocol-relative URLs are classified on the literal spelling, not the defensive view

**Decision.** `is_protocol_relative_url` qualifies a reference only when the **literal** spelling starts with `//` (and not `///`). The host is then matched against a DNS name (a letter and at least one dot) after stripping any `:port` and `?query` / `#fragment`, and only the path segments — not the query — are scanned for `.` / `..`. `is_external_reference` and the three `_iter_referenced_paths` call sites pass the raw token so the classification sees the literal spelling. `_URI_SCHEME` requires `://` (an authority), so a bare `scheme:` such as `file:secrets.pem` is not treated as external and still runs the secret/containment checks. Do not skip `///etc/passwd`, `//../outside`, `\\server\share` UNC paths, encoded `/%2f...` forms (which `defensive_path` would fold to `//`), IPv4 UNC paths, or `//.aws/...`.

**Alternatives.** Classify on `defensive_path(reference)` (the earlier PR #136/#137 approach). Because `defensive_path` folds `\\`→`/` and decodes `%2f`→`/`, a `\\server\share` UNC path or a `/%2fcdn.example.com/...` escape became `//host/...` and was dropped as a network URL — the exact skip holes Sourcery, Cursor and Bugbot flagged on #137. Matching bare `scheme:` as external likewise dropped `file:` paths before the secret check ran.

**Reason.** A network URL is a *literal* `//host/...` or `scheme://...`; a backslash or percent-encoded form is a filesystem spelling and must stay subject to containment. Classifying on the raw spelling closes the UNC/encoded folding holes while keeping the packaging false-positive fix for genuine `//cdn.example.com/lib.js` CDN URLs, including ones with an explicit port or query.

**Evidence.** `test_protocol_relative_external_links_do_not_block_packaging` (now covers port/query), `test_double_slash_local_paths_are_not_skipped_as_protocol_relative` (now covers UNC + encoded DNS hosts), `test_bare_scheme_reference_still_runs_the_secret_name_check`, and `test_external_reference_classifier_does_not_reopen_containment_holes`. Reported in PR #136 and #137 reviews.

## secret_exclusion_message matches the defensive view and excluded directories

**Decision.** Match secret names and excluded directories on the defensive path after stripping `?query` and `#fragment`, including the final component so `.aws` itself is reported. Collapse `.` / `..` before the directory check so `.aws/../notes.md` is not a credential-store hit. Describe credential dirs (`.aws`, `.ssh`, `.azure`, `.gnupg`, `.kube`) as credential stores and other `EXCLUDED_DIRS` entries as excluded directories. Keep treating `#` / `?` suffixes as URL punctuation even on backtick spellings, so `credentials#setup` still names `credentials`.

**Alternatives.** Match the raw spelling and only parent components; skip every `//` prefix. That missed encoded names, query strings, and directory-only references, and it also skipped `//.aws/credentials`.

**Reason.** Authors need the same check-time error packaging already applies via `excluded()`, without blocking a path that lexically mentions `.aws` only as a `..` hop.

**Evidence.** `test_secret_filename_with_fragment_is_still_blocked`, `test_credential_store_directory_reference_is_blocked`, and `test_parent_escape_out_of_excluded_directory_is_not_a_secret_name`. Reported in PR #136 reviews.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:3654cb466f4af10187e6fb970cdb340082294ca19dabbf06e9b244bca8288701 -->

## A self-recorded skip cannot waive release review

**Decision.** Development accepts a recorded, source-bound activation skip. Release validation and packaging require a passing review. A behavioral waiver would require grading provenance tied to the skill manifest and verified independently of the author; no trusted verifier is configured.

**Reason.** A scaffolding-only skill scored 87/100 because scoring is structural. A minimum word count would also penalize legitimately terse skills. The existing evidence checks compare the skill manifest digest and check transcript metadata, PASS rows, and summary consistency. They do not authenticate the evidence or establish that a grader ran.

**Consequence.** Narrow edits can still record a bound skip for development. A release needs a current passing review record. The maintainer must still verify reviewer reports. Editing the toolkit's own reviewed source invalidates its shipped review record until a fresh review is recorded.

**Evidence.** `review_gate._check_behavior_evidence`, `review_gate.analyze(release=…)`, `validate.validate(release=…)`, and the release gate regression tests.

<!-- /coderabbit-ai-generated:v1 -->

## Transcript markers, evidence paths, and the pre-release script

**Decision.** A text transcript is complete only for a `$` prompt, a decorated POSIX prompt (`user@host:~$`), or a PowerShell prompt (`PS C:\...>`), each with a command after it, or a code fence at the start of a line. JSONL is complete only with agent or tool activity and a terminal event. Behavioral evidence must stay inside the skill, be a regular file, and be at most 20 MiB. `grade_behavior` digests the skill before the judge runs and writes no evidence if that digest changes. `PackageStage` archives the snapshot taken at the start of `ReviewStage`. `validate_all.sh` passes `--release` when the target is the toolkit or already has `review.yaml`.

**Reason.** Speaker labels, a blockquote, inline backticks, and a lone `{"type":"result"}` let fabricated transcripts keep PASS rows. An absolute evidence path was read with no size cap. The digest was computed after judging. A direct pipeline caller could change files between review and packaging. `validate_all.sh` is also the CI check for `examples/release-notes`, which has no review record, so `--release` cannot be unconditional.

**Evidence.** `test_superficial_text_markers_are_incomplete`, `test_decorated_shell_prompts_count_as_activity`, `test_result_only_jsonl_is_incomplete`, `test_evidence_path_must_stay_inside_the_skill`, `test_skill_change_during_grading_writes_no_evidence`, `test_package_stage_keeps_the_reviewed_bytes`, and `test_validate_all_release_rejects_a_bound_skip`.
# Security hardening research - 2 December 2026

For PR #140, use deterministic offline checks as an additional boundary rather
than asking a model to certify a skill as safe. Primary-source rationale and
future acceptance criteria are in `docs/SECURITY_RESEARCH.md`.

Preserve advisory analysis for generic credentials and AWS identifiers because
heuristic false alarms are expected. Block recognizable provider-token and
private-key formats only at the final archive stage, using the exact selected
snapshot bytes. Scan retained metadata too; source-controlled ignore comments
cannot waive the guard. No provider verification occurs.

Honor BOM encodings while also inspecting ASCII-compatible raw bytes. Independent
review reproduced a forged-BOM bypass and diagnostic filename leaks; fixes and
regressions cover both, including later and cross-file credential values.
Cap findings explicitly rather than treating an incomplete scan as clean.

Bound stdout line allocation and combined process output even when capture is
disabled. This prevents resource growth; it does not create an OS sandbox.
Large legitimate responses can fail at the disclosed limits.

The research roadmap keeps OS isolation, behavior-based adversarial evaluation,
broader detection measurement, and repository/history scanning as future work.
No live-model safety or comprehensive secret-detection claim is made.
