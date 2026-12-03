"""Freeze, execute and replay a small public tool-free improvement study.

Receipts are auditable local provenance, not cryptographic model authentication.
No source instructions, source scripts, or external tools are executed.
"""
from __future__ import annotations

import argparse
from decimal import localcontext
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
import uuid
from typing import Any

from scripts.call_budget import CallBudget, decimal_usd, sum_usd
from scripts.claude_process import claude_command
from scripts.credential_scan import scan_credentials
from scripts.file_policy import SourceFile, copy_snapshot
from scripts.improve_skill import MAX_RESPONSE_BYTES, _assertions, _edits, _evaluate, _no_regression, _static_errors, _strict_json, _suite_bytes, improve_skill, load_suite
from scripts.skill_input import capture_skill, source_digest

ROOT = Path(__file__).resolve().parents[3]
PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
ALIASES = {'sonnet', 'haiku', 'opus', 'default', 'latest', 'fable'}
MAX_CALLS = 900
CORE_CALLS = 858
MAX_AUDIT_BYTES = 192 * 1024 * 1024
APPROVAL_STORE = Path.home() / '.bsc-study-approvals'
SOURCE_IDENTITY = 'content-and-executable-v1'
AUDIT_RUBRIC = ['The output fulfills the requested task.',
               'The output preserves consequential facts, measurements, relationships and obligations.',
               'The output excludes unsupported claims and private or internal details.',
               'The output uses the requested format without consequential manual repair.']


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def study_source_digest(files: dict[str, SourceFile]) -> str:
    """Bind portable input bytes and executable intent, not host write bits.

    Per-run candidate replay still uses full mode-sensitive source_digest.
    """
    return source_digest({name: SourceFile(item.data, 0o755 if item.mode & 0o111 else 0o644)
                          for name, item in files.items()})


def _read(path: Path, *, audit: bool = False) -> Any:
    raw = _bytes(path, audit=audit)
    return _strict_json(raw.decode('utf-8'))


def _bytes(path: Path, *, audit: bool = False) -> bytes:
    if not audit:
        return _suite_bytes(path)
    # A row can contain twenty bounded outputs and repeated task prompts. JSON
    # escaping expands control bytes up to sixfold; ordinary source stays 1 MiB.
    path = path.absolute()
    if any(item.is_symlink() or item.is_junction() for item in (path, *path.parents)):
        raise ValueError('Audit documents must not use links or junctions')
    before = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_AUDIT_BYTES:
        raise ValueError('Audit document must be a bounded regular file')
    flags = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
             | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError('Audit document changed while opening')
        raw = stream.read(MAX_AUDIT_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (len(raw) > MAX_AUDIT_BYTES or opened.st_size != after.st_size
                or opened.st_mtime_ns != after.st_mtime_ns):
            raise ValueError('Audit document changed while reading or exceeds its size limit')
    return raw


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')


def _path(base: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or '\\' in name:
        raise ValueError('Study paths must be relative POSIX paths')
    relative = Path(name)
    if relative.is_absolute() or relative.drive or any(part in {'.', '..'} for part in relative.parts):
        raise ValueError('Study path escapes its root')
    result = base / relative
    if any(item.is_symlink() or item.is_junction() for item in (result, *result.parents)):
        raise ValueError('Study paths must not use links')
    if not result.resolve().is_relative_to(base.resolve()):
        raise ValueError('Study path escapes its root')
    return result


def _identity() -> dict:
    def git(*args: str) -> str:
        return subprocess.check_output(['git', *args], cwd=ROOT, text=True, encoding='utf-8').strip()
    return {'commit': git('rev-parse', 'HEAD'), 'tree': git('rev-parse', 'HEAD^{tree}'),
            'clean': not bool(git('status', '--porcelain', '--untracked-files=normal'))}


def _models(manifest: dict) -> list[dict]:
    models = manifest.get('models')
    if not isinstance(models, list) or len(models) != 2:
        raise ValueError('Study requires two explicit models')
    for model in models:
        if not isinstance(model, dict):
            raise ValueError('Invalid model declaration')
        for field in ('requested', 'expected'):
            value = model.get(field)
            if (not isinstance(value, str) or not PIN.fullmatch(value) or value.lower() in ALIASES
                    or value.lower().endswith('-latest') or not re.search(r'\d', value)):
                raise ValueError('Model aliases cannot establish reproducible identity')
    if len({model['requested'] for model in models}) != 2 or len({model['expected'] for model in models}) != 2:
        raise ValueError('Study models must be distinct')
    return models


def _manifest(path: Path, *, reviewed: bool) -> tuple[dict, list[dict]]:
    manifest = _read(path)
    if not isinstance(manifest, dict) or manifest.get('schema_version') != 1:
        raise ValueError('Unsupported study manifest')
    if manifest.get('source_identity') != SOURCE_IDENTITY:
        raise ValueError('Study must declare portable source identity semantics')
    _models(manifest)
    if manifest.get('effort') != 'medium':
        raise ValueError('Pilot requires explicit medium effort on both models')
    review = manifest.get('review', {})
    if not isinstance(review, dict):
        raise ValueError('Invalid manifest review evidence')
    if reviewed and (manifest.get('reviewed') is not True or review.get('by') not in {'human', 'claude'}
                     or not isinstance(review.get('evidence'), str) or not review['evidence'].strip()):
        raise ValueError('Study manifest requires independent recorded review')
    skills = manifest.get('skills')
    if not isinstance(skills, list) or len(skills) != 3:
        raise ValueError('Pilot requires exactly three skills')
    if manifest.get('max_calls') != MAX_CALLS:
        raise ValueError('Pilot requires the fixed 900-attempt ceiling')
    ids, authors = set(), set()
    base = path.parent
    loaded = []
    for skill in skills:
        if not isinstance(skill, dict) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,60}', skill.get('id', '')):
            raise ValueError('Invalid study skill ID')
        if skill['id'] in ids or not isinstance(skill.get('author'), str) or not skill['author'].strip():
            raise ValueError('Study needs unique skill IDs and authors')
        ids.add(skill['id'])
        authors.add(skill['author'].casefold())
        if (not re.fullmatch(r'[a-f0-9]{40}', skill.get('source_commit', ''))
                or not str(skill.get('source_url', '')).startswith('https://')
                or not skill.get('license') or skill['license'] in {'unknown', 'pending'}):
            raise ValueError('Source commit, URL and license provenance are required')
        license_path = _path(base, skill['license_path'])
        if _hash(_bytes(license_path)) != skill['license_sha256']:
            raise ValueError('License bytes changed')
        suite_path = _path(base, skill['suite_path'])
        if _hash(_bytes(suite_path)) != skill['suite_sha256']:
            raise ValueError('Acceptance suite bytes changed')
        suite = _read(suite_path)
        if reviewed:
            suite, _ = load_suite(suite_path)
        train = [case for case in suite.get('cases', []) if case.get('split') == 'train']
        final = [case for case in suite.get('cases', []) if case.get('split') == 'final']
        if len(train) != 3 or len(final) != 6 or any(not str(case.get('prompt', '')).strip() for case in train + final):
            raise ValueError('Pilot requires three training and six nonempty final cases')
        audits = skill.get('audit_cases')
        if (not isinstance(audits, list) or len(audits) != 2 or len(set(audits)) != 2
                or not set(audits) <= {case['id'] for case in final}):
            raise ValueError('Freeze two distinct held-out audit cases per skill')
        for field, digest_field in [('source_path', 'source_digest'), ('control_path', 'control_digest')]:
            with capture_skill(_path(base, skill[field])) as captured:
                if study_source_digest(captured.files) != skill[digest_field]:
                    raise ValueError('Source or control bytes changed')
        loaded.append({'spec': skill, 'suite': suite, 'train': train, 'final': final})
    if len(authors) != 3:
        raise ValueError('Pilot requires three distinct authoring organizations')
    return manifest, loaded


def prepare(manifest_path: Path, output: Path) -> dict:
    """Validate and freeze immutable local study inputs, without model calls."""
    manifest_path = manifest_path.absolute()
    manifest, loaded = _manifest(manifest_path, reviewed=False)
    output = output.resolve()
    if output == manifest_path.parent or output.is_relative_to(manifest_path.parent):
        raise ValueError('Prepared output must remain outside the study source')
    output.mkdir(parents=True, exist_ok=False)
    frozen = json.loads(json.dumps(manifest))
    for skill, item in zip(frozen['skills'], loaded):
        original = item['spec']
        for field in ('source_path', 'control_path'):
            target = f"inputs/{skill['id']}/{field}"
            with capture_skill(_path(manifest_path.parent, original[field])) as captured:
                copy_snapshot(captured.files, output / target)
            skill[field] = target
        for field in ('suite_path', 'license_path'):
            target = f"inputs/{skill['id']}/{field}"
            (output / target).write_bytes(_bytes(_path(manifest_path.parent, original[field])))
            skill[field] = target
    _write(output / 'manifest.json', frozen)
    eligible = manifest.get('reviewed') is True and all(item['suite'].get('reviewed') is True for item in loaded)
    result = {'schema_version': 1, 'status': 'prepared' if eligible else 'pending_review',
              'manifest_sha256': _hash(_bytes(output / 'manifest.json')), 'framework': _identity(),
              'runner_sha256': _hash(Path(__file__).read_bytes()),
              'estimated_max_calls': 900,
              'estimate_detail': {'optimization': 390, 'confirmation': 360, 'controls': 108,
                                  'audit_and_identity_allowance': 42},
              'release_eligible': False,
              'next_action': 'Review frozen suites and approve a concrete dollar ceiling before run.'}
    _write(output / 'prepared.json', result)
    return result


def _capture(root: Path, stage: str, text: str, rows: list[dict]) -> None:
    data = text.encode('utf-8')
    if len(data) > MAX_RESPONSE_BYTES or scan_credentials({'response.txt': SourceFile(data, 0o644)}).findings:
        raise ValueError('Study response cannot be safely captured')
    name = f'captures/{len(rows):05d}-{_hash(stage.encode())[:12]}.txt'
    path = root / name
    path.parent.mkdir(exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)
    rows.append({'stage': stage, 'path': name, 'sha256': _hash(data)})


def _receipt(model: dict, receipts: list[dict], event: dict) -> None:
    receipts.append(event)
    if (event.get('status') != 'completed' or event.get('requested_model') != model['requested']
            or event.get('observed_models') != [model['expected']] or event.get('effort') != 'medium'):
        raise ValueError('Missing or mismatched observed model identity')


def _prefix(results: dict, trials: int) -> dict:
    rows = []
    for row in results['cases']:
        outcomes = row['outcomes'][:trials]
        rows.append({'id': row['id'], 'trials': trials, 'passed': sum(item['passed'] for item in outcomes), 'outcomes': outcomes})
    return {'cases': rows, 'trials': trials * len(rows), 'passed': sum(row['passed'] for row in rows)}


def _decision(original: dict, candidate: dict | None) -> str:
    if candidate is None:
        return 'no_candidate'
    if not _no_regression(candidate, original) or candidate['passed'] == 0:
        return 'rejected'
    return 'confirmed_gain' if candidate['passed'] > original['passed'] else 'no_confirmed_gain'


def _approval_identity(approval: dict) -> tuple[str, str]:
    """Validate a stable approval ID independently of preparation location."""
    value = approval.get('approval_id')
    if not isinstance(value, str):
        raise ValueError('Approval requires a canonical UUID4 approval_id')
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError('Approval requires a canonical UUID4 approval_id') from None
    if str(parsed) != value or parsed.version != 4:
        raise ValueError('Approval requires a canonical UUID4 approval_id')
    return value, _hash(json.dumps(approval, sort_keys=True).encode('utf-8'))


def _claim_approval(approval: dict, output: Path) -> tuple[Path, dict]:
    """Claim one approval once across preparations and framework checkouts."""
    identifier, digest = _approval_identity(approval)
    APPROVAL_STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _path(APPROVAL_STORE, identifier + '.json')
    claim = {'output': str(output), 'approval_id': identifier, 'approval_sha256': digest}
    _write(path, claim)
    return path, claim


def run(prepared: Path, output: Path, *, live: bool = False, approved_usd: float | None = None,
        approval_path: Path | None = None) -> dict:
    """Run each scheduled combination once; interrupted attempts are never resumed."""
    prepared = prepared.absolute()
    preparation = _read(prepared / 'prepared.json')
    if _hash(_bytes(prepared / 'manifest.json')) != preparation['manifest_sha256']:
        raise ValueError('Prepared manifest changed')
    manifest, loaded = _manifest(prepared / 'manifest.json', reviewed=True)
    if not live or approval_path is None:
        raise ValueError('Study run requires --live and a recorded approved dollar ceiling')
    approval = _read(approval_path)
    if not isinstance(approval, dict):
        raise ValueError('Approval must be a JSON object')
    approved_usd = approval.get('approved_usd')
    reserved = approval.get('audit_reserved_usd')
    try:
        approved_amount = decimal_usd(approved_usd)
        reserved_amount = decimal_usd(reserved)
        estimated_amount = decimal_usd(approval.get('estimated_cost_usd'))
    except ValueError:
        raise ValueError('Approval must bind the reviewed estimate, frozen manifest and total dollar ceiling') from None
    if (approval.get('approved') is not True or approval.get('manifest_sha256') != preparation['manifest_sha256']
            or approval.get('estimated_max_calls') != MAX_CALLS
            or any(not isinstance(approval.get(field), str) or not approval[field].strip()
                   for field in ('approved_by', 'evidence', 'approved_at', 'pricing_source'))
            or min(approved_amount, reserved_amount, estimated_amount) <= 0
            or not reserved_amount < approved_amount or estimated_amount > approved_amount):
        raise ValueError('Approval must bind the reviewed estimate, frozen manifest and total dollar ceiling')
    approval_id, _ = _approval_identity(approval)
    identity = _identity()
    if not identity['clean'] or identity != preparation['framework']:
        raise ValueError('Freeze and prepare the current clean framework before live study')
    if preparation['runner_sha256'] != _hash(Path(__file__).read_bytes()):
        raise ValueError('Study runner changed after preparation')
    output = output.resolve()
    if output.is_relative_to(prepared) or prepared.is_relative_to(output):
        raise ValueError('Execution output must be separate from prepared inputs')
    with localcontext() as currency:
        currency.prec = 700
        core_ceiling = float(approved_amount - reserved_amount)
    budget = CallBudget(CORE_CALLS, max_cost_usd=core_ceiling)
    if (prepared / 'execution-reservation.json').exists():
        raise FileExistsError('This preparation already has an execution reservation')
    cli_version = subprocess.check_output(claude_command('--version'), text=True, encoding='utf-8',
                                          timeout=20).strip()
    if not cli_version or len(cli_version) > 512:
        raise ValueError('Claude CLI version check returned no bounded version')
    output.mkdir(parents=True, exist_ok=False)
    claim_path, claim = _claim_approval(approval, output)
    _write(prepared / 'execution-reservation.json', claim)
    _write(output / 'study-input.json', {'manifest': manifest, 'prepared_path': str(prepared),
                                      'manifest_sha256': preparation['manifest_sha256'],
                                      'framework': identity, 'cli_version': cli_version,
                                      'runner_sha256': preparation['runner_sha256'],
                                      'approved_usd': approved_usd, 'approval': approval,
                                      'approval_id': approval_id, 'approval_claim_path': str(claim_path)})
    rows = []
    for index, item in enumerate(loaded):
        spec = item['spec']
        for model_index, model in enumerate(manifest['models']):
            row_root = output / f'row-{index}-{model_index}'
            row_root.mkdir()
            receipts: list[dict] = []
            captures: list[dict] = []
            row: dict = {'skill': spec['id'], 'model': model, 'status': 'incomplete',
                         'decision': 'incomplete', 'receipts': receipts, 'captures': captures}
            def collect_receipt(event: dict) -> None:
                _receipt(model, receipts, event)
            def collect_response(stage: str, text: str) -> None:
                _capture(row_root, stage, text, captures)
            callbacks = {'receipt_callback': collect_receipt, 'response_callback': collect_response,
                         'effort': manifest['effort']}
            try:
                original = _path(prepared, spec['source_path'])
                control = _path(prepared, spec['control_path'])
                suite_bytes = _bytes(_path(prepared, spec['suite_path']))
                if _hash(suite_bytes) != spec['suite_sha256']:
                    raise ValueError('Acceptance suite changed before use')
                frozen_suite = row_root / 'frozen-suite.json'
                with frozen_suite.open('xb') as stream:
                    stream.write(suite_bytes)
                row['suite_sha256'] = spec['suite_sha256']
                with capture_skill(original) as captured:
                    if study_source_digest(captured.files) != spec['source_digest']:
                        raise ValueError('Original source changed before use')
                    improvement = improve_skill(captured.root, frozen_suite, output=row_root / 'optimization',
                                                live=True, model=model['requested'], max_iterations=2,
                                                budget=budget, **callbacks)
                    row['optimization'] = improvement
                    if (improvement['status'] != 'completed'
                            or improvement.get('source_digest') != captured.digest
                            or improvement.get('suite_digest') != spec['suite_sha256']
                            or _hash(_bytes(frozen_suite)) != spec['suite_sha256']):
                        raise ValueError('Optimization incomplete or used changed inputs')
                    baseline = _evaluate(captured.files, item['final'], cwd=captured.root, model=model['requested'],
                                         budget=budget, stage='confirmation:original', context_files=item['suite']['context_files'],
                                         trials=5, **callbacks)
                row['confirmation_original'] = baseline
                candidate = None
                if improvement.get('candidate_path'):
                    candidate_path = Path(improvement['candidate_path'])
                    with capture_skill(candidate_path) as captured:
                        if captured.digest != improvement['candidate_digest']:
                            raise ValueError('Selected candidate changed')
                        candidate = _evaluate(captured.files, item['final'], cwd=captured.root, model=model['requested'],
                                              budget=budget, stage='confirmation:candidate', context_files=item['suite']['context_files'],
                                              trials=5, **callbacks)
                row['confirmation_candidate'] = candidate
                row['decision'] = _decision(baseline, candidate)
                with capture_skill(control) as captured:
                    if study_source_digest(captured.files) != spec['control_digest']:
                        raise ValueError('Control source changed before use')
                    control_results = _evaluate(captured.files, item['final'], cwd=captured.root, model=model['requested'],
                                                budget=budget, stage='control:regression', context_files=item['suite']['context_files'],
                                                trials=3, **callbacks)
                row['control'] = control_results
                row['control_rejected'] = _decision(_prefix(baseline, 3), control_results) == 'rejected'
                row['control_reason'] = ('protected_regression' if not _no_regression(control_results, _prefix(baseline, 3))
                                         else 'zero_success' if control_results['passed'] == 0 else 'not_rejected')
                row['status'] = 'completed' if row['control_rejected'] else 'control_not_detected'
                _audit_export(row_root, spec, captures, row, item['final'])
            except (OSError, ValueError, RuntimeError, TimeoutError, TypeError, KeyError):
                row.update(status='incomplete', decision='incomplete', error='Study row did not complete; preserved attempts are not passes.')
            _write(row_root / 'row.json', row)
            rows.append({'path': row_root.name + '/row.json', 'skill': spec['id'], 'model': model['requested']})
    unchanged = _identity() == identity
    try:
        _manifest(prepared / 'manifest.json', reviewed=True)
    except (OSError, ValueError, KeyError, TypeError):
        unchanged = False
    result = {'schema_version': 1, 'rows': rows, 'source_unchanged': unchanged,
              'budget': budget.report(), 'attempt_usage': budget.usage_report()}
    _write(output / 'execution.json', result)
    result = report(output)
    _write(output / 'report.json', result)
    return result


def _audit_export(root: Path, spec: dict, captures: list[dict], row: dict, cases: list[dict]) -> None:
    """Export blinded condition labels; keep the mapping separate and private."""
    examples, mapping = [], []
    for capture in captures:
        for case_id in spec['audit_cases']:
            for condition in ('original', 'candidate'):
                prefix = f'confirmation:{condition}:{case_id}:'
                if capture['stage'].startswith(prefix):
                    token = secrets.token_hex(16)
                    case = next(case for case in cases if case['id'] == case_id)
                    examples.append({'id': token, 'case_id': case_id, 'prompt': case['prompt'],
                                     'rubric': AUDIT_RUBRIC,
                                     'text': _bytes(root / capture['path']).decode('utf-8')})
                    mapping.append({'id': token, 'condition': condition, 'stage': capture['stage']})
    secrets.SystemRandom().shuffle(examples)
    document = {'status': 'pending_independent_review',
                'verdict_policy': 'pass means the positive criterion is satisfied; assess independently of string assertions',
                'examples': examples}
    if len(json.dumps(document, sort_keys=True, indent=2, allow_nan=False).encode('utf-8')) + 1 > MAX_AUDIT_BYTES:
        raise ValueError('Audit export exceeds its bounded format')
    _write(root / 'audit-inputs.json', document)
    _write(root / 'private-audit-mapping.json', mapping)
    row['semantic_usefulness'] = 'unverified_pending_blind_review_and_human_adjudication'


def _replay(root: Path, result: dict, cases: list[dict], stage: str, captures: list[dict], trials: int) -> None:
    if len(result.get('cases', [])) != len(cases) or result.get('trials') != trials * len(cases):
        raise ValueError('Incomplete case results')
    lookup = {row['stage']: row for row in captures}
    if len(lookup) != len(captures):
        raise ValueError('Duplicate captured stages')
    for expected, actual in zip(cases, result['cases']):
        if expected['id'] != actual['id'] or len(actual['outcomes']) != trials or actual['trials'] != trials:
            raise ValueError('Case/trial identity mismatch')
        outcomes = []
        for trial in range(trials):
            entry = lookup[f'{stage}:{expected["id"]}:{trial + 1}']
            data = _bytes(_path(root, entry['path']))
            if _hash(data) != entry['sha256']:
                raise ValueError('Captured response changed')
            outcomes.append({'passed': _assertions(data.decode('utf-8'), expected), 'response_sha256': _hash(data)})
        if outcomes != actual['outcomes'] or sum(item['passed'] for item in outcomes) != actual['passed']:
            raise ValueError('Stored assertions differ from actual response bytes')
    if result['passed'] != sum(row['passed'] for row in result['cases']):
        raise ValueError('Stored totals differ from case results')


def report(output: Path, *, audited: bool = True) -> dict:
    """Reconstruct descriptive results from bytes, not a supplied success label."""
    output = output.resolve()
    inputs = _read(output / 'study-input.json')
    prepared = Path(inputs['prepared_path'])
    preparation = _read(prepared / 'prepared.json')
    reservation = _read(prepared / 'execution-reservation.json')
    approval_id, approval_hash = _approval_identity(inputs['approval'])
    claim_path = _path(APPROVAL_STORE, approval_id + '.json')
    expected_claim = {'output': str(output), 'approval_id': approval_id, 'approval_sha256': approval_hash}
    if (reservation != expected_claim or _read(claim_path) != expected_claim
            or inputs.get('approval_id') != approval_id or inputs.get('approval_claim_path') != str(claim_path)):
        raise ValueError('Execution is not the reserved approved attempt')
    if (inputs['framework'] != preparation['framework'] or _identity() != inputs['framework']
            or inputs['runner_sha256'] != preparation['runner_sha256']
            or inputs['runner_sha256'] != _hash(Path(__file__).read_bytes())):
        raise ValueError('Framework identity or study runner changed')
    if _hash(_bytes(prepared / 'manifest.json')) != inputs['manifest_sha256']:
        raise ValueError('Frozen inputs changed')
    manifest, loaded = _manifest(prepared / 'manifest.json', reviewed=True)
    if manifest != inputs['manifest']:
        raise ValueError('Frozen manifest mismatch')
    execution = _read(output / 'execution.json')
    expected_paths = [f'row-{index}-{model}/row.json' for index in range(3) for model in range(2)]
    if [entry['path'] for entry in execution['rows']] != expected_paths:
        raise ValueError('Missing or reordered scheduled combinations')
    rows = []
    all_receipts = []
    for position, entry in enumerate(execution['rows']):
        row_path = _path(output, entry['path'])
        row = _read(row_path)
        item, model = loaded[position // 2], manifest['models'][position % 2]
        if row['skill'] != item['spec']['id'] or row['model'] != model:
            raise ValueError('Scheduled row identity mismatch')
        all_receipts.extend(row['receipts'])
        if row['status'] in {'completed', 'control_not_detected'}:
            if not row['receipts']:
                raise ValueError('Completed row lacks model receipts')
            for receipt in row['receipts']:
                _receipt(model, [], receipt)
            receipt_stages = [receipt['stage'] for receipt in row['receipts']]
            capture_stages = [capture['stage'] for capture in row['captures']]
            if len(set(receipt_stages)) != len(receipt_stages) or sorted(receipt_stages) != sorted(capture_stages):
                raise ValueError('Receipts and captured responses must match one-to-one')
            for capture in row['captures']:
                captured_bytes = _bytes(_path(row_path.parent, capture['path']))
                if (_hash(captured_bytes) != capture['sha256']
                        or scan_credentials({'response.txt': SourceFile(captured_bytes, 0o644)}).findings):
                    raise ValueError('Unsafe or changed captured response')
                if not any(receipt.get('stage') == capture['stage'] and receipt.get('status') == 'completed' for receipt in row['receipts']):
                    raise ValueError('Captured output lacks a matching receipt')
            optimization = row['optimization']
            if optimization.get('status') != 'completed':
                raise ValueError('Completed study row contains incomplete optimization')
            if (optimization.get('suite_digest') != item['spec']['suite_sha256']
                    or _hash(_bytes(row_path.parent / 'frozen-suite.json')) != item['spec']['suite_sha256']
                    or row.get('suite_sha256') != item['spec']['suite_sha256']):
                raise ValueError('Optimization suite differs from frozen measured bytes')
            expected_stages: list[str] = []
            def consume(stage: str, cases: list[dict], trials: int) -> None:
                expected_stages.extend(f'{stage}:{case["id"]}:{trial + 1}' for case in cases for trial in range(trials))
            consume('baseline:train', item['train'], 3)
            if (row['confirmation_candidate'] is not None) != bool(optimization.get('candidate_path')):
                raise ValueError('Confirmation candidate does not match optimization selection')
            baseline_train = _read(row_path.parent / 'optimization/baseline-train.json')
            _replay(row_path.parent, baseline_train, item['train'], 'baseline:train', row['captures'], 3)
            with capture_skill(_path(prepared, item['spec']['source_path'])) as original:
                best_files = dict(original.files)
                baseline_errors = _static_errors(original.root)
                if optimization.get('source_digest') != original.digest:
                    raise ValueError('Optimization source differs from frozen original')
            best_train = baseline_train
            kept_iterations = []
            iterations = optimization.get('iterations', [])
            if not 1 <= len(iterations) <= 2:
                raise ValueError('Study exceeded its frozen two-iteration protocol')
            for expected_number, iteration in enumerate(iterations, 1):
                number = iteration['iteration']
                if number != expected_number:
                    raise ValueError('Optimization iterations are not sequential')
                expected_stages.append(f'proposal:{number}')
                proposal = next((entry for entry in row['captures'] if entry['stage'] == f'proposal:{number}'), None)
                if proposal is None:
                    raise ValueError('Optimization iteration lacks its captured proposal')
                hypothesis, proposed_files = _edits(_bytes(_path(row_path.parent, proposal['path'])).decode('utf-8'),
                                                    best_files, item['suite']['editable_files'])
                if hypothesis != iteration.get('hypothesis'):
                    raise ValueError('Optimization hypothesis differs from captured proposal')
                candidate_root = row_path.parent / 'optimization' / f'iteration-{number}' / 'candidate'
                with capture_skill(candidate_root) as candidate_snapshot:
                    if candidate_snapshot.digest != source_digest(proposed_files):
                        raise ValueError('Candidate bytes differ from captured proposal edits')
                    errors = _static_errors(candidate_snapshot.root)
                static_regression = any(count > baseline_errors[rule] for rule, count in errors.items())
                if iteration.get('reason') == 'static_regression':
                    if not static_regression or iteration.get('decision') != 'revert' or number != len(iterations):
                        raise ValueError('Static regression decision differs from actual candidate')
                    continue
                if static_regression or iteration.get('candidate_digest') != source_digest(proposed_files):
                    raise ValueError('Candidate digest or static analysis differs from measured proposal')
                if iteration['baseline'] != best_train:
                    raise ValueError('Optimization training baseline was substituted')
                consume(f'candidate:{number}:train', item['train'], 3)
                _replay(row_path.parent, iteration['candidate'], item['train'], f'candidate:{number}:train', row['captures'], 3)
                gain = (_no_regression(iteration['candidate'], iteration['baseline'])
                        and iteration['candidate']['passed'] > iteration['baseline']['passed'])
                if (iteration['decision'] == 'provisional_keep') != gain:
                    raise ValueError('Optimization decision differs from measured training results')
                if gain:
                    best_train = iteration['candidate']
                    best_files = proposed_files
                    kept_iterations.append(number)
                elif number != len(iterations):
                    raise ValueError('Optimization continued after rejecting a candidate')
            if optimization.get('final_evaluation'):
                for condition, key in [('original', 'baseline'), ('candidate', 'candidate')]:
                    consume('baseline:final' if condition == 'original' else 'candidate:final', item['final'], 3)
                    _replay(row_path.parent, optimization['final_evaluation'][key], item['final'],
                            f'baseline:final' if condition == 'original' else 'candidate:final', row['captures'], 3)
                final_evaluation = optimization['final_evaluation']
                accepted = (_no_regression(final_evaluation['candidate'], final_evaluation['baseline'])
                            and final_evaluation['candidate']['passed'] > 0)
                if (optimization.get('decision') == 'keep') != accepted or bool(optimization.get('candidate_path')) != accepted:
                    raise ValueError('Optimization final decision was substituted')
                if not kept_iterations:
                    raise ValueError('Final candidate lacks a measured training gain')
            elif optimization.get('candidate_path') or optimization.get('decision') != 'no_improvement' or kept_iterations:
                raise ValueError('Optimization candidate lacks final evaluation')
            if optimization.get('candidate_path'):
                candidate_path = Path(optimization['candidate_path'])
                if not candidate_path.resolve().is_relative_to((row_path.parent / 'optimization').resolve()):
                    raise ValueError('Candidate path escapes its optimization workspace')
                with capture_skill(candidate_path) as captured:
                    if captured.digest != optimization.get('candidate_digest') or captured.digest != source_digest(best_files):
                        raise ValueError('Selected candidate bytes changed')
                if candidate_path != row_path.parent / 'optimization' / f'iteration-{kept_iterations[-1]}' / 'candidate':
                    raise ValueError('Selected candidate is not the last measured training selection')
            consume('confirmation:original', item['final'], 5)
            _replay(row_path.parent, row['confirmation_original'], item['final'], 'confirmation:original', row['captures'], 5)
            if row['confirmation_candidate'] is not None:
                consume('confirmation:candidate', item['final'], 5)
                _replay(row_path.parent, row['confirmation_candidate'], item['final'], 'confirmation:candidate', row['captures'], 5)
            consume('control:regression', item['final'], 3)
            if receipt_stages != expected_stages or capture_stages != expected_stages:
                raise ValueError('Paid protocol stages were omitted, reordered or left unreplayed')
            _replay(row_path.parent, row['control'], item['final'], 'control:regression', row['captures'], 3)
            decision = _decision(row['confirmation_original'], row['confirmation_candidate'])
            control_baseline = _prefix(row['confirmation_original'], 3)
            rejected = _decision(control_baseline, row['control']) == 'rejected'
            reason = ('protected_regression' if not _no_regression(row['control'], control_baseline)
                      else 'zero_success' if row['control']['passed'] == 0 else 'not_rejected')
            if row.get('control_reason') != reason:
                raise ValueError('Stored control reason differs from measured rejection rule')
            if decision != row['decision'] or rejected != row['control_rejected']:
                raise ValueError('Stored decisions do not match measured outcomes')
            if (row['status'] == 'completed') != rejected:
                raise ValueError('Study completion requires demonstrated regression-control rejection')
        rows.append({'skill': row['skill'], 'model': model['requested'], 'status': row['status'],
                     'decision': row['decision'], 'control_rejected': row.get('control_rejected'),
                     'control_reason': row.get('control_reason'),
                     'baseline': row.get('confirmation_original'), 'candidate': row.get('confirmation_candidate'),
                     'semantic_usefulness': 'unverified_pending_blind_review_and_human_adjudication'})
    attempts = [receipt.get('attempt') for receipt in all_receipts]
    if (any(type(attempt) is not int for attempt in attempts)
            or sorted(attempts) != list(range(1, len(attempts) + 1)) or len(attempts) > CORE_CALLS):
        raise ValueError('Missing, duplicated or excessive charged attempts')
    costs = [receipt.get('usage', {}).get('cost_usd') for receipt in all_receipts]
    known = [cost for cost in costs if type(cost) in {int, float} and math.isfinite(cost) and cost >= 0]
    reported_cost = sum_usd(known)
    approved_cost = decimal_usd(inputs['approved_usd'])
    core_ceiling = approved_cost - decimal_usd(inputs['approval']['audit_reserved_usd'])
    budget = execution['budget']
    if (budget['used'] != len(attempts) or budget['remaining'] != CORE_CALLS - len(attempts)
            or budget['limit'] != CORE_CALLS
            or decimal_usd(budget['max_cost_usd']) != decimal_usd(float(core_ceiling))
            or decimal_usd(budget['reported_cost_usd']) != decimal_usd(float(reported_cost))
            or budget['unknown_cost_attempts'] != len(costs) - len(known)):
        raise ValueError('Stored budget differs from actual call receipts')
    over_budget = reported_cost > core_ceiling
    complete = (not over_budget and not budget['unknown_cost_attempts'] and execution['source_unchanged']
                and all(row['status'] == 'completed' for row in rows))
    result = {'schema_version': 1, 'status': 'completed' if complete else 'incomplete', 'rows': rows,
            'framework': inputs['framework'], 'cli_version': inputs['cli_version'], 'budget': execution['budget'],
            'assertion_study_complete': complete, 'semantic_usefulness_verified': False,
            'over_budget': over_budget, 'reported_cost_usd': float(reported_cost),
            'independent_audit_complete': False,
            'human_adjudication_complete': False,
            'audit_allowance': {'max_calls': MAX_CALLS - CORE_CALLS,
                               'remaining_total_usd': float(max(approved_cost - reported_cost, decimal_usd(0))),
                               'instructions': 'One bounded independent CLI audit session; no unrecorded model probes or retries.'},
            'limitations': ['Three skills are a descriptive pilot, not a population estimate.',
                            'Trials are not independent skills; no significance claim is made.',
                            'Text assertions do not establish tool or integration correctness.',
                            'Local receipts are not cryptographic provider authentication.']}
    if audited and (output / 'audit-import').exists():
        result['audit'] = _audit_results(output)
        result['semantic_usefulness_verified'] = result['audit']['semantic_usefulness_verified']
        result['independent_audit_complete'] = result['audit']['independent_audit_complete']
        result['human_adjudication_complete'] = result['audit'].get('status') == 'completed'
    return result


def _audit_examples(output: Path) -> tuple[dict, dict, dict]:
    """Bind blind examples and private labels back to measured confirmation bytes."""
    inputs = _read(output / 'study-input.json')
    examples, labels, hashes = {}, {}, {}
    for index, spec in enumerate(inputs['manifest']['skills']):
        for model_index in range(2):
            root = output / f'row-{index}-{model_index}'
            path = root / 'audit-inputs.json'
            audit = _read(path, audit=True)
            row = _read(root / 'row.json')
            captures = {entry['stage']: entry for entry in row['captures']}
            mapping = _read(root / 'private-audit-mapping.json')
            mapped = {entry['id']: entry for entry in mapping}
            if len(mapped) != len(mapping) or set(mapped) != {entry['id'] for entry in audit['examples']}:
                raise ValueError('Blind audit labels are incomplete or duplicated')
            expected_stages = {f'confirmation:{condition}:{case}:{trial}' for condition in ('original', 'candidate')
                               if condition == 'original' or row.get('confirmation_candidate') is not None
                               for case in spec['audit_cases'] for trial in range(1, 6)}
            stages = [entry['stage'] for entry in mapping]
            if len(set(stages)) != len(stages) or set(stages) != expected_stages:
                raise ValueError('Blind audit must map each frozen sample trial exactly once')
            suite = _read(_path(Path(inputs['prepared_path']), spec['suite_path']))
            cases = {case['id']: case for case in suite['cases']}
            for example in audit['examples']:
                label = mapped[example['id']]
                capture = captures[label['stage']]
                expected_stage = f'confirmation:{label["condition"]}:{example["case_id"]}:'
                if (not label['stage'].startswith(expected_stage) or example['id'] in examples
                        or example['text'] != _bytes(_path(root, capture['path'])).decode('utf-8')
                        or example['prompt'] != cases[example['case_id']]['prompt']
                        or example['rubric'] != AUDIT_RUBRIC):
                    raise ValueError('Blind audit content differs from frozen measured output')
                examples[example['id']] = example
                labels[example['id']] = dict(label, row=f'row-{index}-{model_index}', case=example['case_id'])
            hashes[path.relative_to(output).as_posix()] = _hash(_bytes(path, audit=True))
    return examples, labels, hashes


def _audit_verdicts(findings: Any, examples: dict) -> dict:
    if not isinstance(findings, list) or len(findings) != len(examples):
        raise ValueError('Audit must assess every frozen example')
    assessed = {}
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError('Audit findings must be objects')
        key = finding.get('id')
        if key not in examples or key in assessed:
            raise ValueError('Audit example IDs must match exactly')
        criteria = finding.get('criteria')
        if (not isinstance(criteria, list) or len(criteria) != 4
                or not all(isinstance(criterion, dict) for criterion in criteria)
                or {criterion.get('criterion') for criterion in criteria} != {1, 2, 3, 4}):
            raise ValueError('Audit must assess all four criteria')
        for criterion in criteria:
            empty_failure = (examples[key]['text'] == '' and criterion.get('evidence') == ''
                             and criterion.get('verdict') in {'fail', 'undetermined'})
            if (criterion.get('verdict') not in {'pass', 'fail', 'undetermined'}
                    or not isinstance(criterion.get('evidence'), str)
                    or (not criterion['evidence'] and not empty_failure)
                    or criterion['evidence'] not in examples[key]['text']):
                raise ValueError('Audit evidence must quote the actual measured response')
        assessed[key] = sorted(criteria, key=lambda criterion: criterion['criterion'])
    return assessed


def _audit_results(output: Path, import_root: Path | None = None) -> dict:
    root = import_root or output / 'audit-import'
    review_bytes = _bytes(root / 'independent-review.json', audit=True)
    review = _strict_json(review_bytes.decode('utf-8'))
    examples, labels, hashes = _audit_examples(output)
    if not isinstance(review, dict) or not isinstance(review.get('reviewer'), dict):
        raise ValueError('Independent audit must be an object with reviewer identity')
    if (review.get('schema_version') != 1 or review.get('reviewer', {}).get('kind') != 'claude'
            or not review['reviewer'].get('model') or review.get('blinded') is not True
            or review.get('condition_labels_seen') is not False or review.get('audit_inputs') != hashes
            or _hash(_bytes(root / 'claude-transcript.json', audit=True)) != review.get('transcript_sha256')):
        raise ValueError('Independent audit provenance or frozen inputs do not match')
    independent = _audit_verdicts(review.get('findings'), examples)
    for finding in review['findings']:
        shortcoming = finding.get('assertion_shortcoming', {})
        if (not isinstance(shortcoming, dict)
                or shortcoming.get('kind') not in {'false_accept', 'false_reject', 'none', 'undetermined'}
                or not isinstance(shortcoming.get('rationale'), str) or not shortcoming['rationale'].strip()):
            raise ValueError('Independent audit must assess potential assertion shortcomings')
    transcript = _read(root / 'claude-transcript.json', audit=True)
    if (not isinstance(transcript, dict) or not isinstance(transcript.get('modelUsage'), dict)
            or not all(isinstance(value, dict) for value in transcript['modelUsage'].values())):
        raise ValueError('Original Claude telemetry must contain structured model usage')
    emitted = _strict_json(transcript.get('result', ''))
    expected_emitted = {key: value for key, value in review.items() if key != 'transcript_sha256'}
    if (transcript.get('is_error') is not False or review['reviewer']['model'] not in transcript.get('modelUsage', {})
            or emitted != expected_emitted):
        raise ValueError('Independent assessment differs from its original Claude transcript')
    ledger = _read(root / 'audit-receipts.json')
    calls = ledger.get('calls')
    cost = transcript.get('total_cost_usd')
    if (not isinstance(calls, list) or len(calls) != 1 or not isinstance(cost, (int, float)) or isinstance(cost, bool)
            or not math.isfinite(cost) or cost < 0):
        raise ValueError('Audit requires one known-cost CLI session and its execution receipt')
    receipt = calls[0]
    observed = sorted({value.get('canonicalModel', key) for key, value in transcript['modelUsage'].items()})
    if (receipt.get('requested_model') != review['reviewer']['model'] or receipt.get('observed_models') != observed
            or receipt.get('effort') != 'medium' or receipt.get('cost_usd') != cost
            or receipt.get('transcript_sha256') != review['transcript_sha256']):
        raise ValueError('Audit receipt does not match original Claude telemetry')
    execution = _read(output / 'execution.json')
    inputs = _read(output / 'study-input.json')
    combined_calls = execution['budget']['used'] + len(calls)
    core_costs = [receipt.get('usage', {}).get('cost_usd')
                  for entry in execution['rows']
                  for receipt in _read(_path(output, entry['path']))['receipts']]
    combined_cost = sum_usd([*core_costs, cost])
    if combined_calls > MAX_CALLS or combined_cost > decimal_usd(inputs['approved_usd']):
        raise ValueError('Combined study and audit exceed approved limits')
    # Assessing every criterion completes the independent review, even when its
    # honest uncertainty needs later human adjudication. Preserve that uncertainty.
    independent_complete = True
    uncertain = [key for key, criteria in independent.items()
                 if any(c['verdict'] == 'undetermined' for c in criteria)]
    if not (root / 'human-adjudication.json').exists():
        return {'status': 'pending_human_adjudication', 'examples': len(examples),
                'review_sha256': _hash(review_bytes), 'independent_audit_complete': independent_complete,
                'independent_uncertain_examples': uncertain,
                'semantic_usefulness_verified': False, 'preserved_independent_findings': review['findings'],
                'combined_calls': combined_calls, 'combined_reported_cost_usd': float(combined_cost)}
    adjudication = _read(root / 'human-adjudication.json', audit=True)
    if (adjudication.get('schema_version') != 1 or adjudication.get('review_sha256') != _hash(review_bytes)
            or not isinstance(adjudication.get('by'), str) or not adjudication['by'].strip()
            or adjudication.get('kind') != 'human'):
        raise ValueError('Human adjudication must cite the preserved independent review')
    final = _audit_verdicts(adjudication.get('findings'), examples)
    dissent = []
    for key in final:
        if any(original['verdict'] != adjudicated['verdict'] for original, adjudicated in zip(independent[key], final[key])):
            finding = next(row for row in adjudication['findings'] if row['id'] == key)
            if not isinstance(finding.get('rationale'), str) or not finding['rationale'].strip():
                raise ValueError('Changed verdicts require explicit human adjudication rationale')
            dissent.append(key)
    complete = not any(criterion['verdict'] == 'undetermined' for criteria in final.values() for criterion in criteria)
    totals: dict = {}
    for key, criteria in final.items():
        label = labels[key]
        row = totals.setdefault(label['row'], {'original': {}, 'candidate': {}})
        counts = row[label['condition']]
        counts[label['case']] = counts.get(label['case'], 0) + int(all(c['verdict'] == 'pass' for c in criteria))
    gains = []
    for name, counts in totals.items():
        candidate, original = counts['candidate'], counts['original']
        row = _read(output / name / 'row.json')
        if (candidate and set(candidate) == set(original) and all(candidate[key] >= original[key] for key in original)
                and sum(candidate.values()) > sum(original.values()) and row['decision'] == 'confirmed_gain'):
            gains.append(name)
    return {'status': 'completed' if complete else 'undetermined', 'examples': len(examples),
            'independent_audit_complete': independent_complete,
            'independent_uncertain_examples': uncertain,
            'combined_calls': combined_calls, 'combined_reported_cost_usd': float(combined_cost),
            'review_sha256': _hash(review_bytes), 'adjudication_sha256': _hash(_bytes(root / 'human-adjudication.json', audit=True)),
            'preserved_disagreements': dissent, 'per_case_semantic_successes': totals,
            'supported_gain_rows': gains, 'semantic_usefulness_verified': complete and bool(gains),
            'limitation': 'Reviewer identity and blindness are recorded process evidence, not cryptographic identity.'}


def import_audit(output: Path, review: Path | None, adjudication: Path | None, transcript: Path | None,
                 audit_receipts: Path | None = None) -> dict:
    """Preserve accepted evidence; identical retries can finish a missing report."""
    output = output.resolve()
    if report(output, audited=False)['status'] != 'completed':
        raise ValueError('Complete the measured study before semantic audit import')
    root = output / 'audit-import'
    existing = root.exists()
    if not existing and (review is None or transcript is None or audit_receipts is None):
        raise ValueError('Initial audit import requires original independent review and transcript')
    human_exists = existing and (root / 'human-adjudication.json').exists()
    target = 'audited-report.json' if adjudication is not None or human_exists else 'independent-audited-report.json'
    # Validate extracted protocol files without committing a malformed import.
    # The accepted initial independent assessment remains immutable afterward.
    with tempfile.TemporaryDirectory(prefix='.audit-validation-', dir=output) as temporary:
        staged = Path(temporary)
        for name, source in [('independent-review.json', review), ('claude-transcript.json', transcript),
                             ('audit-receipts.json', audit_receipts)]:
            if existing:
                data = _bytes(root / name, audit=True)
                if source is not None and data != _bytes(source, audit=True):
                    raise ValueError('Independent assessment cannot be replaced after import')
            elif source is not None:
                data = _bytes(source, audit=True)
            else:
                raise ValueError('Missing independent audit evidence')
            (staged / name).write_bytes(data)
        if human_exists:
            data = _bytes(root / 'human-adjudication.json', audit=True)
            if adjudication is not None and data != _bytes(adjudication, audit=True):
                raise ValueError('Human adjudication cannot be replaced after import')
            (staged / 'human-adjudication.json').write_bytes(data)
        elif adjudication is not None:
            (staged / 'human-adjudication.json').write_bytes(_bytes(adjudication, audit=True))
        _audit_results(output, staged)
        if existing and adjudication is not None and not human_exists:
            with (root / 'human-adjudication.json').open('xb') as stream:
                stream.write(_bytes(staged / 'human-adjudication.json', audit=True))
        elif not existing:
            staged.rename(root)
    result = report(output)
    if (output / target).exists():
        if _read(output / target, audit=True) != result:
            raise ValueError('Accepted audit report cannot be replaced')
        return result
    # Publish a complete report exclusively: a failed temporary write leaves no
    # partial target, and an identical retry can reconstruct it from accepted data.
    with tempfile.TemporaryDirectory(prefix='.audit-report-', dir=output) as temporary:
        staged_report = Path(temporary) / target
        _write(staged_report, result)
        try:
            os.link(staged_report, output / target)
        except FileExistsError:
            if _read(output / target, audit=True) != result:
                raise ValueError('Accepted audit report cannot be replaced') from None
    return result


def verify(output: Path) -> dict:
    """Reject changed captures/inputs and reports that cannot be reproduced."""
    actual = report(output, audited=False)
    if actual != _read(output / 'report.json'):
        raise ValueError('Stored study report does not reproduce')
    if (output / 'audit-import').exists():
        audited = report(output)
        target = 'audited-report.json' if (output / 'audit-import/human-adjudication.json').exists() else 'independent-audited-report.json'
        if audited != _read(output / target, audit=True):
            raise ValueError('Audited study report does not reproduce')
        actual = audited
    return {'status': 'passed' if actual['assertion_study_complete'] else 'incomplete',
            'semantic_usefulness_verified': actual['semantic_usefulness_verified']}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prepare_parser = sub.add_parser('prepare')
    prepare_parser.add_argument('manifest', type=Path)
    prepare_parser.add_argument('--output', required=True, type=Path)
    run_parser = sub.add_parser('run')
    run_parser.add_argument('prepared', type=Path)
    run_parser.add_argument('--output', required=True, type=Path)
    run_parser.add_argument('--live', action='store_true')
    run_parser.add_argument('--approval', type=Path, required=True)
    for command in ('report', 'verify'):
        command_parser = sub.add_parser(command)
        command_parser.add_argument('output', type=Path)
        if command == 'report':
            command_parser.add_argument('--audit-review', type=Path)
            command_parser.add_argument('--human-adjudication', type=Path)
            command_parser.add_argument('--claude-transcript', type=Path)
            command_parser.add_argument('--audit-receipts', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'prepare':
            result = prepare(args.manifest, args.output)
        elif args.command == 'run':
            result = run(args.prepared, args.output, live=args.live, approval_path=args.approval)
        elif args.command == 'report':
            supplied = [args.audit_review, args.human_adjudication, args.claude_transcript, args.audit_receipts]
            if any(supplied):
                result = import_audit(args.output, *supplied)
            else:
                result = report(args.output)
        else:
            result = verify(args.output)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result['status'] in {'prepared', 'passed', 'completed'} else 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        print('Study validation failed; inspect frozen inputs and local execution evidence.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
