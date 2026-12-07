# Local adversarial testing

Run all seven attack-surface suites from the repository root:

```powershell
python security_audit.py --output security-results.json
python security_audit.py --vector filesystem --vector process
```

The vectors cover filesystem/archive containment, process transport, evaluation
evidence, source-bound review, source rules, the loopback viewer, and reporting.
Each vector runs in its own bounded subprocess. Missing suites, collection errors,
timeouts, output-limit violations and test failures cannot count as a pass. Reports
retain a bounded output tail and identify platform skips in the pytest summary.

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

The changes ported from the author-only development workspace preserve current
repository behavior, licensing and attribution. Independently authored helpers
and tests do not certify exclusive ownership of all retained code. Current-main
implementations are retained where replacing them would regress newer features.
