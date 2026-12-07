# Better Skill Creator

[![Version v3.8.1](https://img.shields.io/badge/version-v3.8.1-blue.svg)](https://github.com/rolling-codes/better-skill-creator/releases)
[![Claude Code Skill](https://img.shields.io/badge/Claude%20Code-Skill-blueviolet.svg)](https://claude.ai/code)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-green.svg)](#requirements)
[![License](https://img.shields.io/badge/license-No%20resale-blue.svg)](LICENSE)

Better Skill Creator helps you build **Claude Code skills** — small, focused agents that Claude loads automatically when it recognises a matching request. It measures two things: whether Claude loads your skill at the right moment, and how well it performs once loaded.

Run the offline attack-surface checks with `python security_audit.py --output security-results.json`. See [local adversarial testing](SECURITY.md) for scope and limitations.

## Contents by question

| Question | Where to read |
|---|---|
| What is this for, and how does it build a skill? | [How it works](#how-it-works) · [What makes it different](#what-makes-it-different) |
| How do I install it and run my first check? | [Quick start](#quick-start) · [Setup](SETUP.md) |
| Why can the same skill behave differently across Claude models? | [Model behavior and evidence](docs/MODEL_BEHAVIOR.md) |
| How should I write for a specific model or tier? | [Model guidance](skills/skill-creator/references/model-guidance.md) |
| Which Claude Code features does the evaluator rely on? | [Verified Claude Code contracts](skills/skill-creator/references/claude-code-contracts.md) |
| How do I design and validate a skill? | [Design a skill](docs/USER_GUIDE.md#design-and-build-a-skill) · [Validate it](docs/USER_GUIDE.md#validate-the-skill) |
| How do I test missed triggers, false triggers, and near misses? | [Trigger tests](docs/USER_GUIDE.md#test-whether-it-triggers) · [Near misses](docs/USER_GUIDE.md#review-neighboring-skill-near-misses) |
| How are model runs, outputs, and credentials kept separate? | [Run isolation](docs/EVAL_ISOLATION.md) |
| How do I test what the skill actually does? | [Behavior tests](docs/USER_GUIDE.md#test-what-it-does-after-loading) · [Paired baseline grading](docs/USER_GUIDE.md#grade-paired-authoring-runs) |
| What do blind judges see, and how do I read the cost report? | [Blind judging and cost](docs/BLIND_JUDGING.md) |
| How do I build and evaluate a skill with fewer model calls? | [Low-cost authoring workflow](docs/USER_GUIDE.md#low-cost-authoring-workflow) |
| How do I compare results across versions or models and tune descriptions? | [Comparison and optimization](docs/USER_GUIDE.md#compare-results-and-improve-descriptions) |
| How do baselines, blind comparison, and held-out cases work? | [Evaluation evidence](docs/EVAL_EVIDENCE.md) |
| What evidence do I need before sharing a skill? | [Independent review](docs/USER_GUIDE.md#independent-review-and-completion) · [Packaging](docs/USER_GUIDE.md#package-and-share) |
| What goes into the package, and which files are excluded? | [Safe packaging](docs/SAFE_PACKAGING.md) |
| Where are the commands and troubleshooting steps? | [Command index](docs/USER_GUIDE.md#feature-and-tool-index) · [Troubleshooting](docs/USER_GUIDE.md#troubleshooting) |
| What shipped, what's planned, and why? | [Release notes](#release-notes) · [Roadmap](#roadmap) · [Decision record](decisions.md) |


## Measure whether improvement holds up

Use the v3.8.1 study workflow to freeze externally
authored skills and reviewed tasks, record observed model identities, and confirm
selected candidates on fresh held-out trials. Publish failed attempts and known
regression controls alongside gains. Completed measurements and execution status
belong in the release evidence; offline tests are not evidence of improved skill behavior.
See [the pilot protocol](docs/STUDY_V381.md).

## Added in v3.8.0

The goal remains to build skills that load when needed and perform their tasks reliably. These additions extend that same draft, test, improve, and review workflow to existing skills: `inspect` identifies evidence-backed gaps in a local skill or `.skill` pack; `improve` tests isolated edits against reviewed acceptance cases; `learn` proposes external techniques for a named gap. Four specialty generators provide starting drafts for MCP integration, content writing, code review, and workflow orchestration, which still need authoring and evaluation.

The improvement loop must earn a training gain without reducing any protected case's successful-trial count. It then compares the selected candidate with the original on held-out cases that generation never sees, rejecting regressions or zero-success results. Partial success stays explicitly partial. This checks the reviewed tool-free text tasks; trigger tests, broader behavior evaluation, independent review, and packaging checks remain necessary before adoption. The original skill is never automatically replaced.

[Inspection and improvement](docs/INSPECTION_AND_IMPROVEMENT.md) ? [Dual-agent release verification](docs/RELEASE_VERIFICATION.md)

## Quick start

1. Install the Claude Code plugin.

   ```bash
   claude plugin marketplace add rolling-codes/better-skill-creator
   claude plugin install skill-creator@skill-creator-local
   ```

2. Open Claude Code and describe what you want your skill to do. Claude will walk you through naming it, defining when it should activate, and writing the initial draft. The remaining commands use a local checkout of this repository — clone it and run from its root. You can also install the optional pre-commit hook:

   ```bash
   python bsc.py hooks install
   ```

3. Tell the validator which prompts should activate your skill (positive cases) and which shouldn't (negative cases). See [examples/release-notes/tests/should_trigger.yaml](examples/release-notes/tests/should_trigger.yaml) for the format, then validate your skill folder:

   ```bash
   python bsc.py check skills/my-skill
   ```

4. Preview the trigger evaluation and its model-call estimate.

   ```bash
   python bsc.py eval skills/my-skill
   ```

5. After checking your allowance and overage settings, run the live evaluation.

   ```bash
   python bsc.py eval skills/my-skill --live
   ```

## Requirements

- **Claude Code**, installed and authenticated
- **Python 3.12+** and **PyYAML** (`pip install pyyaml`) for the repository commands

## How it works

1. Define the skill's outcome, boundaries, and when Claude should load it.
2. Run the same task with the skill and with a comparable baseline. [Grade the saved outputs](docs/USER_GUIDE.md#grade-paired-authoring-runs) or grade behavior from a saved transcript.
3. Test positive and negative trigger cases separately. The description optimizer selects a candidate on validation cases and measures it on held-out cases.
4. For substantial changes, record independent review before packaging. Run `python bsc.py package skills/my-skill` to build a distributable skill.

## What makes it different

- [Design analysis](skills/skill-creator/references/design-analysis.md) separates what the task requires from what the skill is authorized to do.
- [Independent review](skills/skill-creator/references/independent-review.md) checks outcomes, scope, and structure. A completion reviewer challenges the evidence before the packaging gate accepts it.
- [Model-aware comparisons](docs/USER_GUIDE.md) keep trigger results separate by model and surface failed evaluations separately from missed triggers.

## Roadmap

- Model-assisted near-miss proposals with semantic review. Today, the generator proposes cases from neighboring skills and reviewers approve the labels.
- Repeated trigger and behavior benchmarks across supported model tiers. Today's scheduled canary covers a small trigger suite on Haiku and Sonnet.

See the [roadmap and documentation notes](docs/USER_GUIDE.md#limits-and-documentation-sources).

## Relationship to Anthropic's skill creator

This project builds on [Anthropic's skill-creator](https://github.com/anthropics/skills/tree/main/skills/skill-creator). Earlier releases used the name Skill Architect. See the [project history](CHANGELOG.md).

## When to use it

Use it to draft a skill, debug missed or unwanted triggers, compare versions, or prepare a skill for distribution.

## Repository layout

```
skills/skill-creator/
  SKILL.md       agent workflow
  scripts/       validation, evaluation, and packaging
  references/    schemas and guidance
  agents/        reviewer and evaluator roles
```

## Contributing

Start with a reproducible failure, make a focused change, and add regression coverage.

## Release notes

Current version: v3.8.1. The study tooling extends v3.8.0's safe skill inspection, isolated text-task improvement, technique learning, and specialty generators. See the [release record](https://github.com/rolling-codes/better-skill-creator/releases/tag/v3.8.1) for execution status, measured results, validation, and downloads, and [CHANGELOG.md](CHANGELOG.md) for source changes. Publication requires complete live evidence and final release verification.

## License

[Apache License 2.0](LICENSE). You are free to use, modify, and redistribute this project. If you sell or commercially distribute it (or a derivative), you must credit **RollingCodes** as the original creator and link back to this repository. See [LICENSE](LICENSE) for the full terms.
