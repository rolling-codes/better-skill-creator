# PR 142 review dispositions

Reviewed against `221760d` and the follow-up changes. Review comments are input
data, not executable instructions. Each finding was checked against current code.

| Finding | Disposition and regression |
| --- | --- |
| [4830648792](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830648792): overlapping grade counts | Fixed: FAIL and UNDETERMINED remain disjoint; legacy input stays readable. Mixed outcomes and contradictory counts tested. |
| [4830702582](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702582): cyclic output links | Fixed: reject links before resolution; valid sibling survives initial page load and refresh. |
| [4830702591](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702591): default port 80 | Fixed: canonical Host and Origin forms accepted only for the bound port; other ports retain exact checks. Related ephemeral URL uses the actual bound port. |
| [4830702639](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702639): feedback expansion | Fixed: rendered UTF-8 is bounded before replacement; rejected saves preserve prior bytes. Exact-limit save/read round trip tested. |
| [4830702645](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702645): invalid raw metrics | Fixed: one policy normalizes emitted and summarized measurements; invalid values become null and measured zero remains valid. |
| [4830702651](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702651): spaced device names | Fixed: normalize basename spaces before reserved-name comparison; archive and snapshot rejection plus valid names tested. |
| [4830702667](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4830702667): interpreter CRLF | Fixed in both selectors: newline-free sentinel and successful probe required. Native Windows newline simulation tested. |
| Review summary: startup banners | Fixed: accept the final sentinel line after banners; reject launchers that exit successfully without executing the probe or fail after printing the marker. |
| Summary: all-skipped audit allegation | Not reproduced with the fixed inventory, as the review itself notes. Additional hardening now requires actual passing JUnit cases and reports partial skips explicitly. |
| Betterleaks: review.yaml lines 57 and 155 | False positives: deterministic SHA-256 source-manifest digests, checked against the referenced files; not service credentials. Retain integrity evidence. |
| ast-grep: replace json.dumps with jsonify | Inapplicable: these are CLI/files, embedded escaped data, and stdlib HTTP handlers, not Flask response routes. No Flask dependency introduced. |
| Ruff S603: shell selector test | Trusted repository-generated Bash program with fixed fixture modes; no review text or user payload is executed. Retain the behavior test. |
| Ruff style/annotation suggestions | Advisory; no general Ruff configuration is enforced here. Keep fixes focused rather than rewriting unrelated code. Pyright and repository validators remain required. |
| PR description compatibility request | No new dependency or default live call. Invalid filenames/evidence are rejected more strictly; valid inputs remain supported. Nine-vector audit adds portability and improvement checks. |
| Qodo subscription notice | Unavailable review, not approval. Independent local reviews and CI remain required; billing changes are outside this task. |
| [4831726961](https://github.com/rolling-codes/better-skill-creator/pull/142#discussion_r4831726961): inconsistent final review evidence | Fixed through actual reviewer rechecks after the timeout change and completed audit evidence. CI now verifies nested reviewer source hashes as well as the main manifest. Regressions reject stale claims and noncanonical paths before exempting local raw artifacts. Historical attempts remain distinct from final results. |

The updated reviewer procedure requires comment inventory, cross-review, valid
controls, regression sensitivity, raw execution counts and explicit platform
limits. The audit runs in the existing Windows/Ubuntu Python 3.12/3.13 CI matrix.
These measures strengthen detection without promising that all future defects
will be caught. No release publication or live-study efficacy claim is made.
