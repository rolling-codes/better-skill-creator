# Independent Codex and Claude release verification

Each framework component requires actual test execution by Codex and separately
by Claude Code. Reviewing another report or changing its runner label does not
count. The release CLI baseline is Claude Code 2.1.318; record the actual model
and version. Scheduled latest-CLI probes remain separate.

Finish genuine source-bound skill review, then commit all source. Each agent uses
a fresh context and writes its initial report before reading the other's findings.
Store evidence outside tracked source, in the ignored `runs/` tree:

```bash
python .github/scripts/release_evidence.py run --runner codex --model codex --output runs/release/codex
python .github/scripts/release_evidence.py run --runner claude --model sonnet --output runs/release/claude
python .github/scripts/release_evidence.py gate --codex runs/release/codex/report.json --claude runs/release/claude/report.json
```

The Claude command must actually be invoked by the separate Claude session.
Retain its original transcript. This provides auditable local provenance, not
cryptographic authentication of reviewer identity.

The runner refuses uncommitted source and existing output directories. It records
commit/tree and acceptance-runner hashes, environment, commands, exit codes, logs
and artifact hashes. Checks cover the full pytest suite, validators, types, doctor,
examples, packaging, actual archive bytes and plugin validation. The labeled
credential corpus emits detection/false-alarm results for its curated patterns.

The gate recomputes component coverage from actual JUnit, checks expected command
arguments and logs, rejects missing/failed/altered artifacts, and independently
verifies archive contents. Both reports must match current clean source and the
same canonical archive hash. Keep evidence in its original locations because
receipt arguments bind output paths. Empty or entirely skipped components cannot
pass. Platform-specific skips remain visible and require Windows/Ubuntu coverage.

Any source change invalidates both reports. Fix findings, rerun affected checks
with both agents, complete genuine review for changed skill source, freeze a new
commit and rerun final verification. Preserve earlier reports. Changed fixtures
or rubrics also invalidate comparisons.

Release requires both reports, current review, the passing four-environment CI
matrix, consistent metadata and the verified canonical archive. Missing auth,
broken transport, unavailable Claude or skipped mandatory trials leave the
applicable verification incomplete. Curated offline tests do not establish
general safety or authenticated provider readiness. Tagging/publication remain
separate from preparing this candidate.

For the v3.8.1 study release, the ordinary `gate` establishes engineering
acceptance only. Publication additionally requires the replayable live pilot:

```bash
python .github/scripts/release_evidence.py publish-gate --codex runs/release/codex/report.json --claude runs/release/claude/report.json --study runs/v381-study
```

This verifies study evidence against the same frozen release commit. Missing or
incomplete live evidence blocks publication even when every offline test passes.
Semantic usefulness remains unverified without blinded review and human
adjudication; completed negative assertion-study outcomes may still be published.
