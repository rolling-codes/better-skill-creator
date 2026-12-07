"""Run trigger checks and optional complete, evidence-backed behavior grading."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import yaml

# Direct file invocation still works (validate_all.sh runs this as a module).
# Keep the toolkit on sys.path so `python scripts/skill_test.py` can import
# sibling modules without shadowing the stdlib.
TOOLKIT_ROOT=Path(__file__).resolve().parent.parent
if str(TOOLKIT_ROOT) not in sys.path:
    sys.path.insert(0,str(TOOLKIT_ROOT))
from scripts.claude_process import call_claude_text
from scripts.skill_ir import Skill
from scripts.call_budget import CallBudget
from scripts.blind_judging import (
    HumanReviewRequired, grading_prompt, judge_packet, parse_response, pending_grade, read_evidence,
)
from scripts.tests_loader import load_trigger_suite,load_yaml_cases
from scripts.file_policy import behavior_manifest_digest


def load_trigger_yaml(path):
    return load_yaml_cases(path)


def _combine_rc(a,b):
    return 1 if 1 in (a,b) else 2 if 2 in (a,b) else 0


def run_trigger_tests(skill_path,tests_dir,passthrough_args):
    try:
        cases=load_trigger_suite(tests_dir)
        if not cases:
            raise ValueError('No trigger cases found')
        fd,path=tempfile.mkstemp(suffix='.json')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                json.dump(cases,f)
            result=subprocess.run([sys.executable,'-m','scripts.run_eval','--eval-set',path,
                                   '--skill-path',str(Path(skill_path).resolve()),*passthrough_args],
                                  cwd=TOOLKIT_ROOT,capture_output=True,text=True,encoding='utf-8')
        finally:
            Path(path).unlink(missing_ok=True)
        try:
            data=json.loads(result.stdout)
            if not isinstance(data,dict) or not isinstance(data.get('results'),list) or len(data['results'])!=len(cases):
                raise ValueError('Evaluation returned incomplete result rows')
            for row in data['results']:
                print(f"{row.get('status','passed' if row.get('pass') else 'failed').upper()}: {row['query'][:70]}")
            print(json.dumps(data['summary']))
        except (ValueError,KeyError,TypeError) as exc:
            print(f'Error reading evaluation: {exc}');return 1
        return result.returncode if result.returncode in (0,1,2) else 1
    except (OSError,ValueError,yaml.YAMLError) as exc:
        print(f'Error: {exc}');return 1


def is_negative_assertion(text: str) -> bool:
    """Detect if an expectation text is a negative assertion (asserting absence or non-occurrence)."""
    normalized = text.replace("’", "'").replace("‘", "'")
    return bool(re.search(
        r"\b(?:not|cannot|\w+n't|never|without|no|none|nothing|"
        r"avoid(?:s|ed|ing)?|omit(?:s|ted|ting)?|exclud(?:e|es|ed|ing)|"
        r"refrain(?:s|ed|ing)?)\b", normalized, re.I,
    ))


# Activity markers help diagnose text evidence; they do not establish that the
# captured execution finished. Only structured terminal events can do that.
_TEXT_ACTIVITY_RE = re.compile(
    r'(?m)^\s*\$\s+\S'
    r'|^\s*\S[^\n]*[@:][^\n]*[$#]\s+\S'
    r'|^\s*PS\s+\S[^\n]*>\s+\S'
    r'|^[ \t]*```'
)


def verify_transcript_integrity(path: Path | str, text: str | None = None) -> dict:
    """Check captured activity and a final successful Claude session result.

    Plain text cannot establish completeness, even with shell output or balanced
    code fences. This is an evidence check, not authentication of the capture.

    Returns a dict with:
      complete: bool
      format: 'jsonl' | 'text' | 'empty' | 'missing'
      issues: list[str]
    """
    p = Path(path)
    if text is None:
        if not p.is_file():
            return {'complete': False, 'format': 'missing', 'issues': [f'Transcript file does not exist: {p}']}
        try:
            text = p.read_text(encoding='utf-8')
        except Exception as exc:
            return {'complete': False, 'format': 'unreadable', 'issues': [f'Cannot read transcript: {exc}']}

    if not text or not text.strip():
        return {'complete': False, 'format': 'empty', 'issues': ['Transcript content is empty']}

    stripped_lines = [line.strip() for line in text.splitlines() if line.strip()]
    is_jsonl = False
    if stripped_lines and stripped_lines[0].startswith('{') and stripped_lines[0].endswith('}'):
        try:
            json.loads(stripped_lines[0])
            is_jsonl = True
        except Exception:
            is_jsonl = False

    if is_jsonl:
        issues = []
        # Full invocation/result events own matching. Raw stream_event previews
        # are deliberately ignored so the same streamed tool is not counted twice.
        tool_calls: dict[str, bool] = {}
        has_terminal = False
        has_activity = False
        session_ended = False

        def tool_activity(item: dict, keys: tuple[str, ...], *, result: bool, line: int) -> None:
            nonlocal has_activity
            tool_id = next((item[key] for key in keys if key in item), None)
            if not isinstance(tool_id, str) or not tool_id.strip():
                issues.append(f'Line {line}: tool activity requires a nonempty string ID')
                return
            if result:
                if tool_id not in tool_calls:
                    issues.append(f'Line {line}: tool result precedes or lacks its invocation')
                elif tool_calls[tool_id]:
                    issues.append(f'Line {line}: duplicate tool result ID')
                else:
                    tool_calls[tool_id] = True
                    has_activity = True
            elif tool_id in tool_calls:
                issues.append(f'Line {line}: duplicate tool invocation ID')
            else:
                tool_calls[tool_id] = False
                has_activity = True

        def meaningful_text(content: object) -> bool:
            if isinstance(content, str):
                return bool(content.strip())
            if isinstance(content, list):
                return any(
                    isinstance(block, dict) and (
                        (block.get('type') == 'text' and isinstance(block.get('text'), str)
                         and bool(block['text'].strip())) or
                        (block.get('type') == 'thinking' and isinstance(block.get('thinking'), str)
                         and bool(block['thinking'].strip()))
                    ) for block in content
                )
            return False

        for idx, line in enumerate(stripped_lines):
            try:
                event = json.loads(line)
            except Exception as exc:
                issues.append(f'Line {idx+1}: malformed or truncated JSON ({exc})')
                continue

            if not isinstance(event, dict):
                issues.append(f'Line {idx+1}: expected a structured transcript event')
                has_terminal = False
                continue

            etype = event.get('type')
            role = event.get('role')
            message = event.get('message')
            content = message.get('content') if isinstance(message, dict) else None
            assistant = etype == 'assistant' or role == 'assistant'
            if etype == 'message' and isinstance(message, dict) and message.get('role') == 'assistant':
                assistant = True
            if session_ended:
                issues.append(f'Line {idx+1}: event follows terminal session event')
            # Assistant end_turn and API message_stop end a model response,
            # not the Claude agent loop. Only its result can finish a capture.
            has_terminal = False
            if (etype in ('error', 'aborted', 'interrupted') or
                    (etype in ('result', 'stop', 'end', 'done') and event.get('is_error')) or
                    (assistant and (event.get('is_error') or event.get('error') is not None or
                                    (isinstance(message, dict) and
                                     (message.get('is_error') or message.get('error') is not None))))):
                issues.append(f'Line {idx+1}: transcript records an execution error')
            if assistant and (meaningful_text(event.get('content')) or meaningful_text(content)):
                has_activity = True
            if etype in ('tool_use', 'tool_call'):
                tool_activity(event, ('id', 'tool_call_id'), result=False, line=idx+1)
            elif assistant and 'tool_calls' in event:
                calls = event['tool_calls']
                if not isinstance(calls, list):
                    issues.append(f'Line {idx+1}: tool_calls must be a list')
                else:
                    for call in calls:
                        if not isinstance(call, dict):
                            issues.append(f'Line {idx+1}: expected a structured tool invocation')
                        else:
                            tool_activity(call, ('id',), result=False, line=idx+1)

            if etype in ('tool_result', 'tool_response'):
                tool_activity(event, ('tool_use_id', 'id'), result=True, line=idx+1)
            elif role == 'tool':
                tool_activity(event, ('tool_call_id', 'id'), result=True, line=idx+1)

            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get('type') == 'tool_use':
                        tool_activity(block, ('id',), result=False, line=idx+1)
                    elif block.get('type') == 'tool_result':
                        tool_activity(block, ('tool_use_id',), result=True, line=idx+1)

            if etype == 'result':
                session_ended = True
                subtype = event.get('subtype')
                if subtype != 'success':
                    issues.append(f'Line {idx+1}: terminal event does not report success')
                has_terminal = subtype == 'success' and not event.get('is_error')

        missing_results = sum(not complete for complete in tool_calls.values())
        if missing_results:
            issues.append(f'Missing tool results for {missing_results} tool invocation(s)')
        if not has_activity:
            issues.append('JSONL stream has no agent or tool activity')
        if not has_terminal:
            issues.append('JSONL stream lacks a final successful Claude session result')

        return {'complete': len(issues) == 0, 'format': 'jsonl', 'issues': issues}

    issues = []
    raw_lines = text.splitlines()

    code_fences = sum(1 for ln in raw_lines if ln.strip().startswith('```'))
    if code_fences % 2 != 0:
        issues.append('Unclosed code fence indicates truncated transcript')

    tail = '\n'.join(raw_lines[-10:]) if len(raw_lines) >= 10 else text
    if re.search(r'(\[Process interrupted\]|\[Killed\]|TimeoutError:|KeyboardInterrupt|SIGTERM|Traceback \(most recent call last\):)', tail):
        issues.append('Transcript terminates with an abort or unhandled error indicator')

    if len(raw_lines) >= 1 and any(re.match(r'^\s*(Tool|Action):\s*\S+', ln) for ln in raw_lines[-2:]):
        issues.append('Transcript terminates immediately after tool invocation with no observed result')

    if not _TEXT_ACTIVITY_RE.search(text):
        issues.append('Transcript shows no tool activity, code, or conversation structure (possibly fabricated or empty)')

    issues.append('Plain-text transcript has no verifiable terminal session event')

    return {'complete': len(issues) == 0, 'format': 'text', 'issues': issues}


def load_cases(path):
    """Return cases as [{prompt, assertions}] — per-case uniqueness only, no cross-case constraint."""
    data=yaml.safe_load(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data,list) or not data:
        raise ValueError('Behavior cases must be a nonempty list')
    cases=[]
    for item in data:
        if not isinstance(item,dict) or not isinstance(item.get('prompt'),str):
            raise ValueError('Each behavior case needs a prompt')
        values=item.get('expected_behavior')
        if not isinstance(values,list) or not values or any(not isinstance(x,str) or not x.strip() for x in values):
            raise ValueError('Each behavior case needs nonempty expectation strings')
        if len(set(values))!=len(values):
            raise ValueError('Behavior expectations within a case must have unique text')
        cases.append({'prompt':item['prompt'],'assertions':values})
    return cases


def select_case(cases, behavior_case):
    """Return (prompt, assertions) for the selected case.

    Auto-selects when only one case exists. Raises ValueError for missing or
    ambiguous selection in a multi-case suite.
    """
    if len(cases)==1:
        return cases[0]['prompt'],cases[0]['assertions']
    if behavior_case is None:
        raise ValueError(
            f'--behavior-case is required when expected_behavior.yaml has {len(cases)} cases; '
            f'pass one of: {[c["prompt"][:60] for c in cases]}'
        )
    matches=[c for c in cases if c['prompt']==behavior_case]
    if not matches:
        raise ValueError(
            f'No case matched --behavior-case={behavior_case!r}; '
            f'known prompts: {[c["prompt"][:60] for c in cases]}'
        )
    return matches[0]['prompt'],matches[0]['assertions']


def load_expectations(path):
    """Flatten all cases to a single list; asserts global uniqueness (backward compat)."""
    cases=load_cases(path)
    all_texts=[text for c in cases for text in c['assertions']]
    if len(set(all_texts))!=len(all_texts):
        raise ValueError('Behavior expectations must have unique text')
    return all_texts


def validate_grading(grading, expectations, transcript_integrity=None):
    if not isinstance(grading, dict):
        raise ValueError('Grading must be an object')
    rows = grading.get('expectations')
    if not isinstance(rows, list) or len(rows) != len(expectations):
        raise ValueError('Grader must return exactly one judgment per expectation')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('text'), str):
            raise ValueError('Grading requires text expectation')
        raw_verdict = row.get('verdict')
        raw_passed = row.get('passed')
        if raw_verdict is not None:
            if raw_verdict not in ('PASS', 'FAIL', 'UNDETERMINED'):
                raise ValueError(f"Invalid verdict '{raw_verdict}', must be PASS, FAIL, or UNDETERMINED")
            if raw_passed is not None and type(raw_passed) is not bool:
                raise ValueError('passed field, if provided, must be a boolean')
            row['verdict'] = raw_verdict
            row['passed'] = raw_passed if raw_passed is not None else (raw_verdict == 'PASS')
        else:
            if type(raw_passed) is not bool:
                raise ValueError('Grading requires text and a Boolean verdict')
            row['verdict'] = 'PASS' if raw_passed else 'FAIL'
            row['passed'] = raw_passed
        if row['passed'] != (row['verdict'] == 'PASS'):
            raise ValueError('Grading has conflicting verdict and outcome')
        if not isinstance(row.get('evidence'), str) or not row['evidence'].strip():
            raise ValueError('Every verdict requires nonempty evidence')
    if Counter(r['text'] for r in rows) != Counter(expectations):
        raise ValueError('Grading has duplicate, missing, or unexpected expectations')

    # Transcript completeness guard: an incomplete transcript cannot prove ANY
    # assertion (positive or negative) — the judge never saw the full run, so
    # every PASS is unproven, not confirmed. Demote all PASS rows to UNDETERMINED.
    if transcript_integrity and not transcript_integrity.get('complete', True):
        issues_str = '; '.join(transcript_integrity.get('issues', []))
        for row in rows:
            if row['verdict'] == 'PASS':
                row['verdict'] = 'UNDETERMINED'
                row['passed'] = False
                row['evidence'] = f"[UNDETERMINED: Incomplete transcript ({issues_str}) cannot prove this assertion] {row['evidence']}"

    return rows


def grade_behavior(skill_path, transcript, outputs_dir, grade_output, *, behavior_case=None, timeout=60, model=None, budget=None):
    """Grade transcript and optional text outputs against the skill expectations.

    Write validated grading JSON and return 0 for success, 2 for unmet or undetermined expectations,
    or 1 for incomplete grading; charge the model request to the supplied budget.
    """
    try:
        skill_path = Path(skill_path).resolve()
        transcript = Path(transcript).absolute()
        cases = load_cases(skill_path / 'tests/expected_behavior.yaml')
        case_prompt, expectations = select_case(cases, behavior_case)
        skill_name = skill_path.name
        identities = (skill_path.name, str(skill_path), model or "")
        if (skill_path / 'SKILL.md').is_file():
            skill_name = Skill.from_path(skill_path).name
            identities += (skill_name,)
        manifest_digest = behavior_manifest_digest(skill_path)
        try:
            transcript_bytes = read_evidence(transcript)
            transcript_text = transcript_bytes.decode('utf-8')
        except (HumanReviewRequired, UnicodeError) as exc:
            transcript_bytes = None
            integrity = {"complete": False, "issues": ["Transcript requires human review"]}
            packet = None
            reason = str(exc) if isinstance(exc, HumanReviewRequired) else "Transcript is not UTF-8 text"
            pending = [pending_grade(text, reason) for text in expectations]
        else:
            integrity = verify_transcript_integrity(transcript, transcript_text)
            packet, pending = judge_packet(
                expectations, task=case_prompt, transcript=transcript_text, suffix=transcript.suffix,
                integrity=integrity, outputs=Path(outputs_dir) if outputs_dir else None,
                identities=identities,
            )
        judged = []
        budget = budget if budget is not None else CallBudget(1)
        usage_start = len(budget.usage_report())
        if packet is not None:
            raw = call_claude_text(grading_prompt(packet), cwd=TOOLKIT_ROOT, timeout=timeout,
                                   model=model, budget=budget, stage="judge")
            judged = validate_grading(parse_response(raw), packet["expectations"], integrity)
        grading = {"expectations": judged + pending, "blinding": "identity_screened",
                   "human_review_required": [row["text"] for row in judged + pending
                                             if row["verdict"] == "UNDETERMINED"],
                   "attempt_usage": budget.usage_report()[usage_start:]}
        rows = validate_grading(grading, expectations, transcript_integrity=integrity)

        passed = sum(1 for r in rows if r['verdict'] == 'PASS')
        failed = sum(1 for r in rows if r['verdict'] == 'FAIL')
        undetermined = sum(1 for r in rows if r['verdict'] == 'UNDETERMINED')
        total = len(rows)
        overall_verdict = 'PASS' if passed == total else ('UNDETERMINED' if undetermined > 0 and failed == 0 else 'FAIL')

        grading['summary'] = {
            'passed': passed,
            'failed': failed,
            'undetermined': undetermined,
            'total': total,
            'pass_rate': round(passed / total, 4) if total else 0.0,
            'verdict': overall_verdict,
        }

        if behavior_manifest_digest(skill_path) != manifest_digest:
            print('Behavior grading incomplete: skill changed during grading')
            return 1

        grading['provenance'] = {
            'skill_name': skill_name,
            'skill_manifest_sha256': manifest_digest,
            'behavior_case_prompt': case_prompt,
            'transcript_path': str(transcript),
            'transcript_sha256': hashlib.sha256(transcript_bytes).hexdigest() if transcript_bytes is not None else None,
            'transcript_integrity': integrity,
            'model': model,
            'timestamp': datetime.now(timezone.utc).isoformat(),
        }

        # Default is per-transcript so runs sharing a directory don't overwrite each other.
        out = Path(grade_output) if grade_output else transcript.parent / f'{transcript.name}.grading.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        report = json.dumps(grading, ensure_ascii=False, indent=2)
        # review_gate reads exactly <skill>/behavior_evidence.json (or review.yaml's behavior_evidence_path),
        # so the evidence name is fixed. Evidence is written first: a report that exists then always has
        # fresh evidence beside it, even if the process dies between the two writes.
        _write_atomic(out.parent / 'behavior_evidence.json', report)
        _write_atomic(out, report)

        print(f'{passed}/{total} behavior expectations passed ({undetermined} undetermined, {failed} failed). Report: {out}')
        return 0 if overall_verdict == 'PASS' else 2
    except (OSError, ValueError, RuntimeError, TimeoutError, yaml.YAMLError) as exc:
        print(f'Behavior grading incomplete: {exc}')
        return 1


def _write_atomic(path,text):
    """Write via a sibling temp file and rename, so an interrupted write never leaves partial JSON."""
    path=Path(path)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=path.name+'.',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as handle:
            handle.write(text)
        os.replace(tmp,path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def print_behavior_checklist(tests_dir):
    path=Path(tests_dir)/'expected_behavior.yaml'
    if path.is_file():
        for expectation in load_expectations(path):
            print('NOT TESTED: '+expectation)


def build_parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('skill_path');p.add_argument('--grade-transcript');p.add_argument('--outputs-dir')
    p.add_argument('--grade-output');p.add_argument('--grade-only',action='store_true')
    p.add_argument('--behavior-case',help='Exact prompt of the expected_behavior.yaml case to grade; required when the file has multiple cases')
    return p


def main():
    args,other=build_parser().parse_known_args()
    if args.grade_only and not args.grade_transcript:
        print('Error: --grade-only requires --grade-transcript');return 1
    target=Path(args.skill_path).resolve()
    code=0 if args.grade_only else run_trigger_tests(target,target/'tests',other)
    if args.grade_transcript and code!=1:
        code=_combine_rc(code,grade_behavior(target,args.grade_transcript,args.outputs_dir,args.grade_output,behavior_case=args.behavior_case))
    elif not args.grade_only:
        try:
            print_behavior_checklist(target/'tests')
        except (OSError,ValueError,yaml.YAMLError) as exc:
            print(f'Error: {exc}');code=1
    return code

if __name__=='__main__':
    sys.exit(main())
