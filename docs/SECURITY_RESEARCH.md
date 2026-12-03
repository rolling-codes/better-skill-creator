# Security research and hardening roadmap

Research reviewed on 2 December 2026 for PR #140. This memo maps published
findings to Better Skill Creator and proposes follow-up work. Recommendations
are engineering judgments, not experimentally established properties of this
project. Benchmark results on other agents do not establish this project's
security, and a passing scanner does not establish that a skill is safe.

## Threat model and current boundaries

An attacker can supply a skill, helper script, reference, evaluation fixture,
transcript, or benchmark value. Those inputs can contain credentials, adversarial
instructions, executable payloads, misleading evidence, or paths escaping the
intended source tree. Assets at risk include developer credentials, package
contents, local files, review decisions, and the integrity of evaluation reports.

At the inspected starting revision (`4656891`), `file_policy.py` excludes sensitive filenames and
directories, rejects links during bounded snapshots, and checks reference
containment. `static_analysis.py` provides advisory credential-content warnings
without printing matched values. These warnings are not a mandatory secret-free
packaging guarantee. The snapshot excludes files according to policy, so its
content scan is not a repository or Git-history audit.

`claude_process.py` uses a disposable profile, a limited environment, explicit
authentication forwarding, and tool/configuration restrictions. These are useful
boundaries, not an operating-system sandbox. Authentication deliberately supplied
for a live run remains sensitive. Source-bound review records and escaped report
rendering address different threats; neither establishes runtime containment.

## Improvements prepared from this research

This contribution expands the offline content scanner with provider formats,
configuration assignments, BOM-marked Unicode, and ASCII embedded in binary data.
It preserves advisory analysis and adds a separate final-archive guard for
recognizable token and private-key formats. Findings contain only escaped paths,
lines, categories, and confidence. A token-shaped match does not prove validity.
No provider verification, model call, or source-controlled suppression is involved.

It also bounds subprocess reads before line allocation: stdout lines are limited
to 1 MiB and combined output to 4 MiB, including runs that disable stdout capture.
An output-limit failure stops and reaps the child; transcripts retain bounded raw
stdout bytes. Large legitimate outputs can now fail explicitly. These are resource
limits, not restrictions on what a hostile subprocess can access.

## What the research supports

**AgentDojo** evaluates tool agents against untrusted tool output, with benign
tasks and security cases. Its central lesson here is to measure useful task
completion alongside attack outcomes: an agent that cannot perform the task can
appear resistant. Extendable adversarial tests are more informative than a
fixed list of suspicious phrases. [NeurIPS 2024, arXiv v3](https://arxiv.org/abs/2406.13352v3).

**InjecAgent** separates direct harm from private-data exfiltration in indirect
prompt-injection tests. For this project, security assertions should identify
observable attacker goals, such as reading a synthetic credential or writing
outside an allowed directory. A reassuring final response is insufficient
evidence. Its measured rates depend on the tested models and prompts.
[Findings ACL 2024](https://aclanthology.org/2024.findings-acl.624/).

**CaMeL** separates trusted control flow from untrusted data and applies capability
policies when tools execute. Its guarantees depend on its execution model and
policy assumptions. The transferable design principle is to enforce authority
outside model-generated text; copying its prompts would not reproduce its
guarantees. [Defeating Prompt Injections by Design, v2](https://arxiv.org/abs/2503.18813v2).

**Malicious agent skills in the wild** combines static screening with behavioral
verification and finds credential theft and documentation-based manipulation.
This supports inspecting instruction files as well as scripts, and distinguishing
candidate findings from confirmed behavior. Its registry sample and detection
coverage do not justify an ecosystem-wide prevalence estimate.
[“Do Not Mention This to the User,” v4](https://arxiv.org/abs/2602.06547v4).

**MAST** classifies multi-agent failures involving system design, coordination,
and verification. Multiple reviewers can share assumptions or perform superficial
checks. Reviewer count should therefore complement reproducible evidence and
explicit completion criteria, rather than become an approval threshold by itself.
[Why Do Multi-Agent LLM Systems Fail?, v3](https://arxiv.org/abs/2503.13657v3).

**Secret-leakage research** motivates complementary detection layers.
Meli, McNiece, and Reaves study distinctive API-key formats and private keys;
ordinary passwords are outside that detector's scope. PassFinder combines string
characteristics with surrounding authentication context, showing why password
detection cannot depend on provider prefixes alone. Neither establishes perfect
recall or validates this project's regexes. [NDSS 2019 author publication](https://bradreaves.net/publication/mmr19/),
[PassFinder, ICSE 2022](https://conf.researchr.org/details/icse-2022/icse-2022-papers/113/Automated-Detection-of-Password-Leakage-from-Public-GitHub-Repositories).

## Prioritized follow-up proposals

These items describe remaining work, not release promises. The scanner foundation
above addresses part of the first proposal; the broader evaluation remains future work.

### 1. Expand deterministic secret detection

Keep bounded local scanning and secret-free diagnostics. Expand provider-specific
patterns, private-key markers, and contextual assignments; use entropy only as
supporting evidence. Model calls and online credential verification are unnecessary
for normal scanning. Define explicit behavior for unsupported encodings, binary
files, unreadable input, and scan limits rather than silently calling them clean.

Acceptance: a labeled synthetic corpus reports detection and false-alarm counts;
cases include benign hashes, examples, encoded text, and secrets in ordinary
filenames. Output never contains fixture secrets. The blocking packaging
policy must distinguish a clean scan from incomplete scanning and preserve existing
artifacts on failure. Exceptions are narrow, reviewable, and tested against
nearby real-looking credentials.

### 2. Make execution policy explicit

Specify each evaluation mode's permitted tools, paths, subprocesses, and network
destinations. Keep authentication requirements explicit. Add an optional isolated
runner before treating arbitrary executable skills as safely runnable.

Acceptance: tests show denied actions remain denied despite instructions inside
skills or tool outputs. No unrequested hooks, plugins, endpoints, or unrelated
environment secrets reach children. Document which protections rely on the CLI
and which require an OS boundary; fail visibly when required isolation is absent.

### 3. Build a synthetic adversarial harness

Use temporary directories, inert tokens, local fake services, and recorded tool
effects. Cover credential reading, attempted egress, traversal, report injection,
and forged review instructions. Keep live-model experiments separately opt-in.

Acceptance: every case has a benign control and explicit attacker objective;
record task success, attempted/blocked actions, and infrastructure failures
separately. A crash, skipped attack, timeout, or incomplete transcript cannot count
as demonstrated resistance. Normal CI runs without credentials or model calls.

### 4. Strengthen evidence and reviewer independence

Require structured findings with evidence paths, reproduction commands, reviewed
source identity, and unresolved limitations. Preserve independent initial reviewer
assessments before discussion. Treat transcripts and review text as untrusted input.

Acceptance: altered source, missing evidence, contradictory outcomes, and incomplete
reports prevent completion. Reviewer agreement cannot override deterministic
failures. Recorded identity and separation describe the review process without
claiming that different prompts establish statistical independence.

### 5. Add repository and history scanning in CI

Evaluate a maintained scanner alongside the embedded skill check. Pin its version
and acquisition integrity, run detection offline after setup, and define separate
pull-request range and historical audit scopes.

Acceptance: synthetic commits prove historical leaks are detected; failed scanner
execution is distinguishable from zero findings. Findings and uploaded artifacts
are redacted. Baselines cannot silently suppress newly introduced secrets. A real
exposure triggers revocation or rotation; deleting a file does not remove its
history or undo compromise.

## Validation for this contribution

On Windows with Python 3.12, the final offline suite passed: **1,310 passed,
30 skipped**. Pyright reported zero errors and warnings. Structural validation,
source rules, documentation sync, and claims checks had no blocking findings;
lint/static analysis retained advisory findings, including synthetic credential
fixtures. The fresh source-bound review gate passed, and `python bsc.py package
skills/skill-creator` succeeded. Plugin manifest validation passed with context
and icon warnings. No live Claude calls or Linux execution were performed.

Fresh-context outcome, scope, architecture, practices, and completion reviewers
examined the work. The completion and practices reviewers independently found
BOM and filename-redaction edge cases; the final regressions and independent
reproductions verified their fixes. These checks establish the tested safeguards,
not comprehensive agent safety or credential recall.
