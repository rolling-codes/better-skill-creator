# Local adversarial testing

Run all nine attack-surface suites from the repository root:

```powershell
python security_audit.py --output security-results.json
python security_audit.py --vector filesystem --vector process
```

The vectors cover filesystem/archive containment, process transport, evaluation
evidence, source-bound review, source rules, the loopback viewer, reporting,
native interpreter portability, and the skill-improvement/study protocol.
Each vector runs in its own bounded subprocess. Missing suites, collection errors,
timeouts, output-limit violations and test failures cannot count as a pass. Reports
retain a bounded output tail and actual JUnit passed/failed/error/skipped counts.
A zero exit code without readable, nonempty passing execution evidence is an
error; partial platform skips remain explicit and do not imply those paths ran.
The default timeout is 600 seconds per vector; use `--timeout` to override it.

This command runs trusted repository Python code. It is not an OS sandbox for
hostile tests. No model calls or remote targets are part of these suites. Process
tree termination is best effort; Windows filesystem checks retain the documented
concurrent-replacement limitation. Viewer and benchmark evidence readers require
stable input trees on every platform: observed-link checks and final-component
no-follow flags do not anchor every parent directory against concurrent mutation.
Do not modify evidence while it is being read. The package snapshot uses stronger
descriptor-anchored traversal on supported POSIX systems. Run POSIX-specific cases in Linux CI before
making cross-platform claims. A passing regression demonstrates its exercised
property, not the absence of vulnerabilities.

For agent-assisted audits, assign independent agents to filesystem/package writes,
subprocess/evaluation trust boundaries, and viewer/reporting evidence. Start each
with the user request, source and constraints rather than another agent's preferred
conclusions. Use synthetic fixtures and add a reproducing regression for each
confirmed defect. Cross-review fixes, then use a fresh completion adversary and
renew the source-bound review after the last covered edit. Never refresh only the
hashes in an old required review.

Use the [review closure procedure](skills/skill-creator/references/independent-review.md#review-comment-closure-and-regression-evidence)
to account for inline and outside-diff findings. For each valid defect, pair a
reproducing rejection with a valid control, verify the test detects the original
behavior, and cross-review the result with an agent that did not author the fix.
CI executes the audit on Windows and Ubuntu with Python 3.12 and 3.13 and retains
its report alongside test evidence. This is regression coverage, not exhaustive
verification of every framework behavior.

The changes ported from the author-only development workspace preserve current
repository behavior, licensing and attribution. Independently authored helpers
and tests do not certify exclusive ownership of all retained code. Current-main
implementations are retained where replacing them would regress newer features.
