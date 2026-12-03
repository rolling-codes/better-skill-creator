# CI checks and failure evidence

The full matrix supplements [independent Codex and Claude release verification](RELEASE_VERIFICATION.md);
green automation alone does not satisfy the dual-agent release requirement.

Automatic pull-request checks run offline, without Claude credentials or model
calls. The full suite runs on Windows and Ubuntu with Python 3.12 and 3.13.
Matrix failures do not cancel the other environments. Superseded PR runs are
cancelled per environment; each test job has a 15-minute limit.

## Find the actual failure

Open the failing job's summary and download its `ci-evidence-*` artifact:

- `pytest.xml` records test failures, errors, and skips. Logs show skip reasons
  and the 20 slowest tests to help diagnose missing coverage and timeouts.
- `validators.json` records each structural, lint, static-analysis, source-rule,
  documentation, claims, and review check independently, including exit codes
  and elapsed time. One failure does not hide later validators.
- `summary.md` shows both test counts and validator outcomes. Missing or empty
  evidence is explicitly incomplete. Warning-only exits remain visible; unexpected
  exits, timeouts, and failed checks fail the job.

Type checking, doctor, and example validation also run after earlier failures
unless the job is cancelled. Review validity is checked explicitly on PRs as
well as main. The existing source-bound regression remains enabled.

Reproduce from the repository root:

```bash
python -m pip install -r requirements.txt pyright==1.1.414
python -m pytest skills/skill-creator/tests/ tests/ -ra --durations=20 --junitxml=ci-results/pytest.xml
python .github/scripts/ci_checks.py validators --output ci-results
python .github/scripts/ci_checks.py summary --output ci-results
python -m pyright --project .
```

## Verify the distributable

Package preview first builds the toolkit, then independently checks the resulting
ZIP bytes. Verification rejects unsafe entry names, duplicate paths, links,
special/encrypted entries, excluded files, size violations, corrupt data, missing
metadata, stale archived source hashes, and recognized credential formats.
Only verified archives are uploaded. The always-uploaded `package-evidence-*`
artifact retains build reports and the archive verification JSON, including the
archive SHA-256, file count, uncompressed size, and CI source revision on success.

```bash
python bsc.py package skills/skill-creator --output dist --runs-dir runs/package-ci
python .github/scripts/verify_package.py dist/skill-creator.skill --report runs/package-ci/archive-verification.json
```

Archive verification checks consistency with the included review record; it does
not authenticate reviewer identity or prove general runtime safety. Workflow
syntax and security audits also run when CI helper scripts or their tests change.
Live canaries retain their existing separately gated triggers and call limits.
