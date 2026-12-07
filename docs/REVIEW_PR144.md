# PR 144 and 145 reviewer finding closure

Scope: original Better Skill Creator evaluation/evidence integrity repairs for issue #143. No Codex adaptation, live-model efficacy claim, merge or release.

## CodeRabbit review of c298a62

| Comment | Finding | Disposition |
| --- | --- | --- |
| [4832862362](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832862362) | Grader-test digest stale | Fixed in80d637b through LF byte normalization, substantive reviewer rereads, and a newly captured source-bound record; not a hash-only approval refresh. |
| [4832862373](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832862373) | Review record incomplete | Fixed in80d637b through actual outcome/scope/architecture/practices reports and a fresh completion adversary. Subsequent source edits require another review, recorded with this follow-up. |
| [4832862412](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832862412) | Case-insensitive macOS evidence lookup | Fixed by checking volume-level file identity for case-equivalent captured names, while parsing only snapshot bytes. Native Windows and a simulated volume-identity control pass; actual macOS execution remains unverified. |
| [4832862425](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832862425) | Assistant turn end mistaken for session completion | Fixed: only a final successful Claude session result establishes completeness. Actual-shaped truncated stream and successful-result controls added. |
| [4832862440](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832862440) | Link tests miss os.open reads | Fixed: spies observe pathname and descriptor-relative opens, preserve the original anchored-traversal capability decision, and include a successful regular read to prove observation is nonvacuous. |

## Sourcery review of80d637b

| Comment | Finding | Disposition |
| --- | --- | --- |
| [4832888359](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888359) | Contradictory pass/status/trigger measurements | Fixed: derive verdict from bounded finite observations and actual requested threshold, require matching status and summary, and validate every partition. Controls exercise real run_eval aggregation at threshold boundaries. |
| [4832888375](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888375) | Unmatched tool invocation/result IDs | Fixed: require a unique nonempty string invocation ID and exactly one later matching result. Parallel results may complete in either order. |
| [4832888387](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888387) | Turn boundary treated as session completion | Fixed with successful-session-result requirement. |
| [4832888399](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888399) | Non-success terminal passes | Fixed: generic stop/end/done and is_error:false alone do not establish successful session completion. |
| [4832888413](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888413) | Assistant error accepted | Fixed: outer/nested assistant errors invalidate capture even if a later result says success. Recovered tool-result errors remain supported. |
| [4832888427](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888427) | Empty events count as activity | Fixed: require meaningful text/thinking content or validated tool activity. Empty/whitespace envelopes are not activity. |
| [4832888441](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888441) | Unhashable IDs crash grading | Fixed: validate types before lookup; malformed IDs yield incomplete evidence, not TypeError. |
| [4832888450](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832888450) | Intermediate stops invalidate later success | Fixed: only result ends the session; a clean intermediate stop followed by successful result is accepted. |

## Cursor Bugbot review of80d637b

| Comment | Finding | Disposition |
| --- | --- | --- |
| [4832887197](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832887197) | Windows absolute-root case mismatch before fallback | Rejected for the stated Windows case: native probe uppercased the entire absolute path, including root; WindowsPath.relative_to and containment succeeded and the bounded reader returned no findings. This does not establish all macOS absolute-root spelling behavior. |
| [4832887212](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4832887212) | User/tool event counts as terminal | Fixed with successful-session-result requirement; direct non-assistant clean-stop controls reject. |

## Cursor Bugbot follow-up on1214a8e

| Comment | Finding | Disposition |
| --- | --- | --- |
| [4833078048](https://github.com/rolling-codes/better-skill-creator/pull/144#discussion_r4833078048) | Assistant SDK error field ignored | Fixed: a non-null outer or nested assistant `error` invalidates capture, alongside `is_error`. Missing/null error fields and recovered tool errors retain valid controls. The actual SDK parser/types document this field; a rate-limit failure followed by a success result reproduced the prior false completeness. |

## Sourcery follow-up on PR145

| Comment | Finding | Disposition |
| --- | --- | --- |
| [4833170860](https://github.com/rolling-codes/better-skill-creator/pull/145#discussion_r4833170860) | Null SDK error field rejected by blind reader | Fixed: normalize only a null outer error on recognized assistant events before the strict metadata check. Non-null outer/nested assistant errors still require human review, and unknown/identity-bearing metadata remains blocked. End-to-end grade_behavior controls verify a valid null-error capture actually dispatches the stubbed judge and can pass; invalid/error/identity cases do not dispatch. |

## Outside-diff and service limits

- CodeRabbit's jsonify advice concerns JSON test fixture serialization, not a web response. Its password warning is the deliberately malformed verdict string in a rejection test, not a credential. Generic optional Ruff complexity/style advice is not a repository gate; no unrelated style rewrite is included.
- Qodo reports an inactive subscription; no review or approval was obtained.
- CodeRabbit skipped a later automatic check because manual review is required for this OSS repository; a skipped check is not approval. No account/subscription configuration was changed.
- Sourcery's successful check indicates review completion, not absence of its eight findings. Findings are accounted for individually above.
- The scheduled live trigger canary and release-drift jobs intentionally do not run on PR events. They are not counted as passed.

## Verification and coverage

Focused native Windows runs after the latest reviewer fix: transcript/grading279 passed; optimizer128 passed; evidence-reader/review61 passed. Full-project Pyright:0 errors. Independent reviewer reports and completion evidence are renewed after the final source changes. Final-head hosted Windows/Ubuntu Python3.12/3.13 results must be recorded separately; earlier80d results do not certify these edits.

These checks demonstrate exercised properties, not authentication of model-produced evidence or absence of all defects. Plain-text captures remain unverified. This strict capture format ends at the successful result; optional trailing SDK diagnostic events remain conservatively unverified. Raw stream-event tool previews do not own ID matching; complete invocation/result events do. File snapshots retain documented Windows concurrent-mutation limits. Output-only judgments cannot establish process compliance. No live model calls were made for these regressions.
