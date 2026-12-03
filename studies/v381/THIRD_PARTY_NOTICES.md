# Third-party study sources

These snapshots are study inputs, not bundled Better Skill Creator runtime skills.
Files in each `original/` directory are byte-for-byte captures from the pinned
upstream commit. `control/` copies append a clearly labeled deliberately broken
instruction to `SKILL.md`; other files are unchanged. Any future generated
candidate must retain the upstream attribution and identify modified files.

| Study | Author/source | Frozen commit | License copy |
|---|---|---|---|
| Release-note drafting | [GitHub awesome-copilot, github-release](https://github.com/github/awesome-copilot/tree/248b8a4c2574212218cf6b219c9d8c6eca1eefca/skills/github-release) | `248b8a4c2574212218cf6b219c9d8c6eca1eefca` | [MIT](release-notes/LICENSE), Copyright GitHub, Inc. |
| Commit-message drafting | [Sentry skills, commit](https://github.com/getsentry/skills/tree/a582c51ee29d0f35e6ac321340796f77d43da733/skills/commit) | `a582c51ee29d0f35e6ac321340796f77d43da733` | [Apache-2.0](commit-messages/LICENSE), Copyright 2025 Functional Software, Inc. dba Sentry |
| 3P status transformation | [Anthropic skills, internal-comms](https://github.com/anthropics/skills/tree/6e83444ffacecd38b93d1be8381967de84a427f6/skills/internal-comms) | `6e83444ffacecd38b93d1be8381967de84a427f6` | [Apache-2.0](status-updates/LICENSE), Copyright 2026 Anthropic, PBC. |

The repository's own license does not replace these licenses. Third-party names
identify provenance and do not imply endorsement. No repository-level `NOTICE`
file was identified in these three pinned upstream trees during source selection.

`fetch_sources.py` reads only the exact upstream skill/reference/license paths.
It refuses a downloaded file that differs from an existing snapshot. Source
instructions, examples, embedded shell commands, and links are inert review data.
