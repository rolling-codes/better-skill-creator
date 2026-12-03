# What goes into a skill package

Both packaging commands validate a private copy and apply any repairs there. The archive is created as a new file. An existing archive or symlink at the destination blocks creation. [Packaging workflow](USER_GUIDE.md#package-and-share) · [Packager source](../skills/skill-creator/scripts/package_skill.py)

The packager skips known sensitive filenames such as `.env`, private keys, and credential files. It normalizes names before checking for lookalikes such as `.env ` or `notes.pem.`. The archive also excludes designated local state, caches, and generated directories such as `evals/`, `runs/`, and `dist/`. Snapshot checks reject links, junctions, and other special files in the files selected for copying and enforce size limits. [File policy](../skills/skill-creator/scripts/file_policy.py)

A file that `SKILL.md` or `skill.yaml` names is not silently dropped. When its folded name matches that secret-file list, `check` and `package` both fail and name the pattern. For `references/secrets.md`, the message identifies `secrets.*`. Remove credentials before renaming a sanitized example; renaming alone is never a security fix. The same applies to `credentials` or a `*.key` sample. The package report lists paths skipped by policy.

To choose exact files, add a `package-manifest.json` to the skill folder. For example:

```json
{"files": ["SKILL.md", "references/guide.md"]}
```

The manifest must include `SKILL.md` and can list only existing, permitted files. The archive retains the manifest and any existing review record. Content checks inspect those retained files too. Inspect the archive before sharing: detection does not cover every credential or private detail. [Packaging permissions](../skills/skill-creator/PERMISSIONS.md#enforced-core-boundaries)

## Reference containment and credential warnings

The analyzer checks literal and defensively normalized paths for containment before
packaging. Checks cover nested percent encoding, Unicode separator lookalikes,
compatibility characters, backslashes, and invisible marks. File access and archive
entries retain the literal spelling, including legitimate Unicode and percent signs.

Credential-content scanning uses a bounded source snapshot that rejects links.
Warnings identify the file, line, and pattern category without printing matched
values, source excerpts, or token fingerprints. Analysis warnings are advisory.
Immediately before archive creation, the packager scans the exact selected bytes
and blocks recognizable provider-token and private-key formats. Generic credential
assignments and AWS access-key identifiers remain advisory. No provider verification
or network call occurs. Source files cannot opt out with ignore comments.

The scanner handles UTF-8, BOM-marked UTF-16/32, and ASCII tokens inside binary
data. Snapshot size bounds and an early finding cap bound scanning; reaching the
cap never means the remaining source is clean. Arbitrary encodings, split strings,
encrypted data, and nested archives are outside its coverage. Sanitized fixtures
should use obvious placeholders or assemble synthetic tokens only during tests.
See [security research and follow-up criteria](SECURITY_RESEARCH.md).
