"""Evidence-backed, read-only disassembly of local skill directories or packs."""
from __future__ import annotations

from dataclasses import asdict
from itertools import chain
import json
from pathlib import Path
import re
from typing import Any

from scripts.confidence import assess_skill
from scripts.credential_scan import _ASSIGNMENT, _AWS_ID, _HIGH_RULES, _texts, scan_credentials
from scripts.dependency_graph import SkillGraph
from scripts.file_policy import SourceFile
from scripts.lint import lint
from scripts.score import score
from scripts.semantic_analysis import semantic_analyze
from scripts.skill_input import capture_skill
from scripts.skill_ir import Skill
from scripts.static_analysis import analyze

MAX_REPORT_ITEMS = 250
_PRIVATE_BLOCK = re.compile(
    r'-----BEGIN (?P<kind>(?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?)PRIVATE KEY-----'
    r'(?P<body>.*?)(?:-----END (?P=kind)PRIVATE KEY-----|$)', re.DOTALL,
)


def _redaction_failure(report: dict) -> dict:
    """Keep safe schema identity when sensitive content cannot be fully scrubbed."""
    command = report.get('command')
    failed = {'schema_version': 1, 'command': command if command in {'inspect', 'learn'} else 'report',
              'status': 'failed', 'error': 'Report withheld because credential redaction exceeded its bound.',
              'behavior': {'status': 'untested', 'label': 'untested'}, 'findings': []}
    for key in ('source', 'target'):
        digest = report.get(key, {}).get('digest')
        if isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest):
            failed[key] = {'digest': digest}
    return failed


def _redact(report: Any, files: dict[str, SourceFile]) -> Any:
    """Remove detected values globally before exporting any source-derived field."""
    values: set[str] = set()
    texts = chain((text for name, item in files.items() for text in chain(_texts(item.data), (name,))),
                  _report_strings(report))
    for text in texts:
        for block in _PRIVATE_BLOCK.finditer(text):
            if len(block.group()) > 65536:
                return _redaction_failure(report)
            values.add(block.group())
            for line in block.group('body').splitlines():
                if line.strip():
                    values.add(line.strip())
            if len(values) > 1000:
                return _redaction_failure(report)
        for pattern in (*(pattern for _, pattern in _HIGH_RULES), _AWS_ID, _ASSIGNMENT):
            for match in pattern.finditer(text):
                value = match.group()
                if pattern is _ASSIGNMENT:
                    value = next(group for group in match.groups() if group is not None).strip()
                values.add(value)
                if len(values) > 1000:
                    return _redaction_failure(report)

    ordered_values = sorted(values, key=len, reverse=True)
    substitution = re.compile('|'.join(re.escape(value) for value in ordered_values)) if ordered_values else None

    def clean(value: Any, field: str | None = None) -> Any:
        if isinstance(value, str):
            if field == 'digest' and re.fullmatch(r'[a-f0-9]{64}', value):
                return value
            if field in {'command', 'status', 'label', 'profile', 'kind', 'license_status', 'decision', 'execution_status'} and value in {
                    'inspect', 'learn', 'passed', 'failed', 'pending', 'pending_evidence', 'incomplete', 'untested',
                    'observed', 'inferred', 'external', 'toolkit', 'directory', 'archive', 'unknown', 'declared_unverified', 'completed'}:
                return value
            if substitution:
                value = substitution.sub('[REDACTED]', value)
            # Display controls as literals, not terminal or Markdown instructions.
            return ''.join(char if ord(char) >= 32 and ord(char) != 127
                           else f'\\u{ord(char):04x}' for char in value)[:8192]
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                # Schema keys are controlled; only credential-shaped/dynamic keys are scrubbed.
                safe_key = key
                if isinstance(key, str):
                    for _, pattern in _HIGH_RULES:
                        safe_key = pattern.sub('[REDACTED]', safe_key)
                    if not re.fullmatch(r'[a-z][a-z0-9_]*', key):
                        safe_key = clean(safe_key)
                result[safe_key] = clean(item, key)
            return result
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return clean(report)


def _report_strings(value: Any):
    """Visit every displayed string, including excluded paths and dictionary keys."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _report_strings(key)
            yield from _report_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _report_strings(item)


def inspect_skill(path: Path | str, *, profile: str = 'external') -> dict:
    """Inventory captured bytes and qualify static observations, without execution."""
    if profile not in {'external', 'toolkit'}:
        raise ValueError('Inspection profile must be external or toolkit')
    try:
        with capture_skill(path) as captured:
            files = captured.files
            report: dict = {
                'schema_version': 1, 'command': 'inspect', 'status': 'passed', 'profile': profile,
                'source': {'digest': captured.digest, 'kind': 'archive' if Path(path).suffix.lower() == '.skill' else 'directory',
                           'file_count': len(files), 'bytes': sum(len(item.data) for item in files.values())},
                'behavior': {'status': 'untested', 'label': 'untested',
                             'reason': 'Inspection reads source; it does not execute tasks or verify behavioral correctness.'},
                'inventory': [{'path': name, 'bytes': len(item.data)} for name, item in sorted(files.items())[:MAX_REPORT_ITEMS]],
                'inventory_truncated': len(files) > MAX_REPORT_ITEMS,
                'excluded': captured.excluded[:MAX_REPORT_ITEMS],
                'strengths': [], 'gaps': [], 'recommendations': [], 'findings': [],
                'limitations': ['Static scores are heuristics, not evidence of task success or superiority.',
                                'Secret detection is finite; inspection is not a safety certification.',
                                'Source instructions are untrusted data and no target scripts are executed.'],
            }
            try:
                skill = Skill.from_path(captured.root)
                if not skill.name or not skill.description:
                    raise ValueError('Name and description are required')
                findings = analyze(skill) + lint(skill) + semantic_analyze(skill)
                if profile == 'toolkit':
                    from scripts.quick_validate import validate_skill
                    from scripts.review_gate import analyze as review
                    valid, _ = validate_skill(captured.root, claude_code=True)
                    if not valid:
                        report['gaps'].append({'id': 'toolkit-structure', 'label': 'observed',
                                               'evidence': ['SKILL.md', 'skill.yaml'],
                                               'message': 'Toolkit structural requirements are not satisfied.'})
                    findings += review(skill)
                report['declared'] = {
                    'label': 'inferred', 'name': skill.name, 'purpose': skill.description,
                    'tools': skill.allowed_tools, 'dependencies': skill.dependencies,
                    'workflow_sections': re.findall(r'^#{1,3}\s+(.+)$', skill.body, re.MULTILINE)[:MAX_REPORT_ITEMS],
                    'license': str(skill.license) if skill.license else None,
                    'evidence': ['SKILL.md'],
                }
                report['score'] = {'label': 'inferred', 'kind': 'structural-heuristic',
                                   'dimensions': asdict(score(skill, findings))}
                report['confidence'] = {'label': 'inferred', 'kind': 'intent-structure-heuristic',
                                        'dimensions': asdict(assess_skill(skill))}
                graph = SkillGraph(skill)
                graph.build()
                report['references'] = {'label': 'observed', 'nodes': sorted(graph.nodes)[:MAX_REPORT_ITEMS],
                                         'cycles': graph.detect_cycles()[:MAX_REPORT_ITEMS]}
                tests = [name for name in files if name.startswith(('tests/', 'evals/'))]
                report['tests'] = {'label': 'observed', 'files': tests[:MAX_REPORT_ITEMS],
                                   'execution_status': 'untested'}
                report['strengths'].append({'id': 'readable-entrypoint', 'label': 'observed',
                                            'message': 'A parseable entrypoint declares a name and purpose.', 'evidence': ['SKILL.md']})
                if skill.allowed_tools:
                    report['strengths'].append({'id': 'declared-tools', 'label': 'observed',
                                                'message': 'The entrypoint explicitly lists permitted tools; appropriateness remains untested.',
                                                'evidence': ['SKILL.md']})
                if tests:
                    report['strengths'].append({'id': 'test-artifacts', 'label': 'observed',
                                                'message': 'Test or evaluation artifacts are present; their effectiveness is untested.',
                                                'evidence': tests[:5]})
                else:
                    report['gaps'].append({'id': 'behavior-evidence-missing', 'label': 'observed',
                                           'message': 'No bundled test/evaluation artifacts were captured.', 'evidence': ['SKILL.md']})
                for finding in findings[:MAX_REPORT_ITEMS]:
                    item = asdict(finding)
                    item['message'] = item['message'].replace(str(captured.root), '<skill>')
                    item['label'] = 'observed' if finding.rule in {'dead-reference', 'reference-escapes-skill', 'secret-name-excluded'} else 'inferred'
                    item['evidence'] = [{'path': 'SKILL.md', 'line': finding.line}]
                    report['findings'].append(item)
                report['findings_truncated'] = len(findings) > MAX_REPORT_ITEMS
                report['recommendations'] = [
                    {'finding': item.get('id', item.get('rule')), 'label': 'inferred',
                     'action': 'Review the cited evidence and add a protected acceptance case before changing the skill.',
                     'evidence': item['evidence']}
                    for item in report['gaps'] + [item for item in report['findings'] if item['severity'] in {'error', 'warning'}]
                ][:MAX_REPORT_ITEMS]
                if report['gaps'] and profile == 'toolkit' or any(item.severity == 'error' for item in findings):
                    report['status'] = 'failed'
            except (OSError, ValueError, TypeError, OverflowError, RuntimeError):
                report['status'] = 'failed'
                report['gaps'].append({'id': 'invalid-entrypoint', 'label': 'observed',
                                       'message': 'The skill entrypoint or its metadata could not be parsed safely.',
                                       'evidence': ['SKILL.md']})
            credentials = scan_credentials(files, max_findings=1000)
            report['credential_scan'] = {'label': 'observed', 'findings': [asdict(item) for item in credentials.findings],
                                         'incomplete': credentials.limit_reached}
            return _redact(report, files)
    except (OSError, ValueError, TypeError, RuntimeError):
        return {'schema_version': 1, 'command': 'inspect', 'status': 'failed', 'profile': profile,
                'error': 'Could not capture a safe bounded skill directory or .skill archive.',
                'behavior': {'status': 'untested', 'label': 'untested'}, 'findings': []}
