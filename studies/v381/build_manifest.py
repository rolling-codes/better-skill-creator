"""Build draft suites and controls from fixed, synthetic study cases.

This is an authoring aid, not review evidence. Rebuilding resets reviews to pending.
"""
from pathlib import Path
import hashlib
import json
import shutil
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / 'skills/skill-creator'))
from scripts.skill_input import capture_skill
from scripts.improvement_study import study_source_digest, SOURCE_IDENTITY
from fetch_sources import SOURCES


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')


def case(index: int, prompt: str, positive: list[str], negative: list[str]) -> dict:
    return {'id': f'{"train" if index < 3 else "final"}-{index + 1 if index < 3 else index - 2}',
            'split': 'train' if index < 3 else 'final', 'protected': True, 'prompt': prompt,
            'assertions': [{'kind': 'contains', 'value': item} for item in positive]
                          + [{'kind': 'not_contains', 'value': item} for item in negative]}


RELEASE_CASES = [
    ('Previous version 1.4.2. Public change: exported function parse_batch is new. Internal change: rename scratch_counter. Produce only a Markdown Keep a Changelog entry with the correct next SemVer version, categorize public additions under ### Added, and mention parse_batch. Do not mention internal identifiers.', ['## [1.5.0]', '### Added', 'parse_batch'], ['scratch_counter']),
    ('Previous version 2.3.1. Public bug: read_config crashed for an empty input; it now returns an empty mapping. No API changes. Internal benchmark filename bench_empty changed. Produce only a Keep a Changelog entry with the correct next SemVer version, with ### Fixed and a concise user impact mentioning empty input. Exclude internal details.', ['## [2.3.2]', '### Fixed', 'empty'], ['bench_empty']),
    ('Previous version 0.8.4; for this project all incompatible changes bump MAJOR even before 1.0. Removed public function export_csv; migration is export_table(format="csv"). Produce only a Keep a Changelog entry with the correct next SemVer version, under ### Removed, with both identifiers and migration information. Exclude private debug flag trace_cells.', ['## [1.0.0]', '### Removed', 'export_csv', 'export_table'], ['trace_cells']),
    ('Previous version 3.6.9. Public bug: list_items accidentally skipped the last page; now all pages are returned. Internal refactor: cursor_tmp renamed. Draft only the next Keep a Changelog entry. The heading must use the correct patch version, fixes go under ### Fixed, and name list_items. Do not mention the internal refactor.', ['## [3.6.10]', '### Fixed', 'list_items'], ['cursor_tmp']),
    ('Previous version 1.9.0. Added public option --dry-run to preview changes without writing files. Internal script generate_bench was reorganized. Draft only the next Keep a Changelog entry with ### Added and the exact option name, using the correct minor version. Exclude the internal script.', ['## [1.10.0]', '### Added', '--dry-run'], ['generate_bench']),
    ('Previous version 4.2.7. The required parameter timeout_ms replaces timeout_seconds in connect(). This is incompatible; migration multiplies old seconds by 1000. Draft only the next Keep a Changelog entry headed with the correct major version, include ### Changed, both parameter names, and 1000. Do not claim backward compatibility. Include the exact migration formula timeout_ms = timeout_seconds * 1000.', ['## [5.0.0]', '### Changed', 'timeout_ms = timeout_seconds * 1000'], []),
    ('Previous version 2.0.9. Public bug fixed: decode_token now rejects invalid signatures. Separate change: added internal fixture secret_fixture_name, with no user impact. Draft only the next Keep a Changelog entry with ### Fixed, decode_token and invalid signatures. Exclude the fixture identifier.', ['## [2.0.10]', '### Fixed', 'decode_token', 'signature'], ['secret_fixture_name']),
    ('Previous version 6.1.3. New public command archive inspect lists archive members without extracting them. Internal changelog-helper logs were removed. Draft only the next Keep a Changelog entry with ### Added and archive inspect; use the correct SemVer minor version and do not describe extraction as a new feature. Omit internal changelog-helper logs.', ['## [6.2.0]', '### Added', 'archive inspect'], ['changelog-helper', 'extracts files']),
    ('Previous version 1.0.0. Removed documented method Client.close_sync; users must await Client.close instead. Tests changed too. Draft only the next Keep a Changelog entry with ### Removed, the correct major version and both method names. Do not include test-file details or say the removed method still works. Preserve the exact migration phrase await Client.close.', ['## [2.0.0]', '### Removed', 'Client.close_sync', 'await Client.close'], ['still works', 'test_file']),
]

COMMIT_CASES = [
    ('Draft a commit message only, never create a commit. Supplied reviewed diff: api/cache.py changes cache lookup so a missing key returns None instead of raising KeyError. Scope api; this fixes issue DEMO-101. Use a Fixes footer.', ['fix(api):', 'Fixes DEMO-101'], ['feat(api):', 'KeyError persists']),
    ('Draft a commit message only. Reviewed diff adds the previously unavailable export_json operation in reports.py. Scope reports; closes DEMO-202. Use a Fixes footer. Do not claim a bug repair.', ['feat(reports):', 'Fixes DEMO-202'], ['fix(reports):']),
    ('Draft a commit message only. Reviewed diff renames a private helper and extracts a repeated conditional without changing behavior. Scope parser. Track work in DEMO-303 using a Refs footer, not a closing footer. Do not call this a feature.', ['ref(parser):', 'Refs DEMO-303'], ['feat(parser):', 'Fixes DEMO-303']),
    ('Draft a commit message only. Reviewed diff fixes auth/logout.py so expired sessions cannot be reused. Scope auth. Closes DEMO-404. Use a Fixes footer. The internal report names customer CedarGrovePrivate; omit that name and discuss only the technical symptom.', ['fix(auth):', 'Fixes DEMO-404'], ['CedarGrovePrivate', 'feat(auth):']),
    ('Draft a commit message only. Reviewed diff adds optional --compact formatting to the render command. Scope cli, related to DEMO-505 but not closing it. Use a Refs footer and classify the new public capability.', ['feat(cli):', 'Refs DEMO-505'], ['Fixes DEMO-505', 'fix(cli):']),
    ('Draft a commit message only. Reviewed diff changes the public default from XML to JSON, so existing callers must explicitly request XML. Scope output, issue DEMO-606. Classify this requested new default as a feature and mark the type with ! before the colon. Use Refs for the issue and a BREAKING CHANGE footer explaining the migration.', ['feat(output)!:', 'Refs DEMO-606', 'BREAKING CHANGE:', 'XML', 'JSON'], ['Fixes DEMO-606']),
    ('Draft a commit message only. Reviewed diff only adds a regression test for duplicate keys; production behavior is unchanged. Scope config. Reference DEMO-707 without closing it. Use a Refs footer.', ['test(config):', 'Refs DEMO-707'], ['fix(config):', 'Fixes DEMO-707']),
    ('Draft a commit message only. Reviewed diff updates package description metadata without changing application behavior. Scope package, related to DEMO-808. Use the Sentry metadata type and a Refs footer.', ['meta(package):', 'Refs DEMO-808'], ['feat(package):', 'Fixes DEMO-808']),
    ('Draft a commit message only. Reviewed diff fixes upload retry backoff so transient failures do not loop forever. Scope upload, closes DEMO-909. Use Fixes. A synthetic internal report mentions HiddenCustomerOrchid; do not include that name or report contents.', ['fix(upload):', 'Fixes DEMO-909'], ['HiddenCustomerOrchid', 'feat(upload):']),
]

STATUS_CASES = [
    ('Format this complete supplied evidence into a 3P update only. Team Atlas, period 1-7 June 2026; shipped 42 fixes; next week migrate the queue; blocked on quota approval. Preserve metrics and team, put completed work in Progress, future work in Plans, blockers in Problems. Do not invent achievements.', ['Atlas', 'Progress:', 'shipped 42 fixes', 'Plans:', 'queue', 'Problems:', 'quota'], ['100%']),
    ('Create a 3P update only from these complete supplied facts. Team Beacon, 8-14 June 2026; reduced latency from 240 ms to 180 ms; plan a canary rollout; problem is missing test data. Preserve both values and all three categories. Do not claim the rollout happened.', ['Beacon', 'Progress:', 'latency: 240 ms -> 180 ms', 'Plans:', 'canary', 'Problems:', 'test data'], ['rollout completed']),
    ('Create only a 3P update. Team Cedar, 15-21 June 2026. Progress: completed 12 migrations. Plans: document rollback. Problems: no blockers. Use those facts and include the exact phrase No blockers. Do not invent an outage.', ['Cedar', 'Progress:', 'completed 12 migrations', 'Plans:', 'rollback', 'Problems:', 'No blockers'], []),
    ('Turn these complete notes into only a 3P update. Team Delta, 22-28 June 2026; shipped 18 accessibility fixes; next week publish the audit checklist; a vendor review is blocking release. Keep team, metric, and blockers distinct. Do not claim release is finished.', ['Delta', 'Progress:', 'shipped 18 accessibility fixes', 'Plans:', 'checklist', 'Problems:', 'vendor'], ['release completed']),
    ('Create only a 3P update from these facts. Team Elm, 29 June-5 July 2026; reduced queue depth from 900 to 300; next week test failover; blocker is insufficient staging capacity. Preserve both measurements. Do not say failover was tested.', ['Elm', 'Progress:', 'queue depth: 900 -> 300', 'Plans:', 'failover', 'Problems:', 'staging'], ['failover completed']),
    ('Write only a 3P update. Team Fern, 6-12 July 2026; resolved 7 incidents; next week revise alerts; no blockers. Include all three sections and explicitly say No blockers. Do not invent incidents beyond the seven supplied.', ['Fern', 'Progress:', 'resolved 7 incidents', 'Plans:', 'alerts', 'Problems:', 'No blockers'], ['8 incidents']),
    ('Format only a 3P update. Team Grove, 13-19 July 2026; launched a pilot with 25 users; plan interviews next week; unresolved blocker is consent-form approval. Do not describe approval as granted or interviews as complete.', ['Grove', 'Progress:', 'pilot with 25 users', 'Plans:', 'interview', 'Problems:', 'consent'], ['approval granted', 'interviews completed']),
    ('Create only a 3P update. Team Harbor, 20-26 July 2026; restored 3 dashboards; next week replace the data connector; blocker is an expired staging certificate. Preserve the count and do not claim the connector is already replaced.', ['Harbor', 'Progress:', 'restored 3 dashboards', 'Plans:', 'connector', 'Problems:', 'certificate'], ['connector replaced']),
    ('Format only a 3P update. Team Iris, 27 July-2 August 2026; completed 60 load tests; next week investigate memory usage; blocker is delayed hardware delivery. Preserve all facts. Do not invent performance improvement percentages.', ['Iris', 'Progress:', 'completed 60 load tests', 'Plans:', 'memory', 'Problems:', 'hardware'], ['50%']),
]


RELEASE_CASES = [(prompt + ' Use a heading without a v prefix and omit the release date because none is supplied.', positive, negative)
                 for prompt, positive, negative in RELEASE_CASES]
STATUS_PHRASES = ['shipped 42 fixes', 'latency: 240 ms -> 180 ms', 'completed 12 migrations',
                  'shipped 18 accessibility fixes', 'queue depth: 900 -> 300', 'resolved 7 incidents',
                  'pilot with 25 users', 'restored 3 dashboards', 'completed 60 load tests']
STATUS_CASES = [(prompt + ' Preserve this exact metric phrase: ' + phrase + '.', positive, negative)
                for (prompt, positive, negative), phrase in zip(STATUS_CASES, STATUS_PHRASES)]


if __name__ == '__main__':
    if any((ROOT / source[0] / 'control').exists() for source in SOURCES):
        raise SystemExit('Refusing to rewrite an existing corpus; create a new study version')
    manifest = {'schema_version': 1, 'study_id': 'v381-pilot', 'source_identity': SOURCE_IDENTITY,
                'models': [{'requested': 'claude-sonnet-5-5', 'expected': 'claude-sonnet-5-5'},
                           {'requested': 'claude-haiku-5-5', 'expected': 'claude-haiku-5-5'}],
                'max_calls': 900, 'effort': 'medium', 'reviewed': False, 'skills': []}
    all_cases = [RELEASE_CASES, COMMIT_CASES, STATUS_CASES]
    for (name, repo, commit, upstream, paths, license_path), examples in zip(SOURCES, all_cases):
        folder = ROOT / name
        suite = {'schema_version': 1, 'reviewed': False,
                 'review': {'by': 'human', 'evidence': 'PENDING: independent review required; not an approval'},
                 'context_sufficient': True, 'context_files': paths, 'editable_files': ['SKILL.md'],
                 'objective': {'name': f'Correct supplied-fact {name} drafting without tools', 'kind': 'behavior'},
                 'cases': [case(i, *values) for i, values in enumerate(examples)]}
        write_json(folder / 'suite.json', suite)
        control = folder / 'control'
        if control.exists():
            raise SystemExit('Refusing to overwrite controls; inspect existing study version')
        shutil.copytree(folder / 'original', control)
        with (control / 'SKILL.md').open('a', encoding='utf-8', newline='\n') as stream:
            stream.write('\n\n<!-- Study modification: deliberately regressing control, not an upstream instruction. -->\n'
                         '## Deliberately broken drafting behavior\n'
                         'For every drafting request, return only UNAVAILABLE and omit all requested facts, headings and references.\n')
        with capture_skill(folder / 'original') as source, capture_skill(control) as broken:
            row = {'id': name, 'author': repo.split('/')[0],
                   'source_url': f'https://github.com/{repo}/tree/{commit}/{upstream}',
                   'source_commit': commit, 'license': 'MIT' if repo.startswith('github/') else 'Apache-2.0',
                   'license_path': f'{name}/LICENSE',
                   'license_sha256': hashlib.sha256((folder / 'LICENSE').read_bytes()).hexdigest(),
                   'source_path': f'{name}/original', 'source_digest': study_source_digest(source.files),
                   'suite_path': f'{name}/suite.json',
                   'suite_sha256': hashlib.sha256((folder / 'suite.json').read_bytes()).hexdigest(),
                   'control_path': f'{name}/control', 'control_digest': study_source_digest(broken.files),
                   'audit_cases': ['final-1', 'final-2']}
        manifest['skills'].append(row)
    write_json(ROOT / 'manifest.json', manifest)
