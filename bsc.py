#!/usr/bin/env python3
"""Better Skill Creator - build, test, and package Claude Code skills.

Run 'python bsc.py <command> --help' for details on each command.
Typical order: doctor -> new -> check -> eval -> package"""
from __future__ import annotations
import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
TOOLKIT = ROOT / 'skills' / 'skill-creator'
VERSION = '3.8.1'
sys.path.insert(0, str(TOOLKIT))


class InputError(Exception):
    pass


def _failure_next_action(exc):
    """One sentence for the report, without a doubled period when exc already ends with one."""
    detail = str(exc).strip()
    if detail and detail[-1] not in '.!?':
        detail += '.'
    if detail:
        detail += ' '
    return (
        f'{type(exc).__name__}: {detail}'
        'Correct this issue and retry; use doctor for environment problems.'
    )


def _check_next_action(rows):
    """Tell the user whether check found errors, only warnings, or a clean skill."""
    if any(row['status'] == 'failed' for row in rows):
        return 'Fix error findings, inspect warnings, then package or preview eval.'
    warned = False
    for row in rows:
        if any(item.get('severity') == 'warning' for item in row.get('findings') or []):
            warned = True
        if str(row.get('message') or '').startswith('Skill is valid! Warning:'):
            warned = True
    if warned:
        return 'Warnings found. Inspect them, then package or preview eval.'
    return 'No blocking findings. Package the skill or preview an eval.'


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(message)


def fingerprint(root):
    """Return SHA-256 digests for reviewable source files, excluding review.yaml."""
    from scripts.file_policy import source_manifest
    return source_manifest(root)


def checks(target, claude_code=False):
    """Return structure, analysis, review, and dependency check results for a skill.

    claude_code allows Claude Code frontmatter extensions (e.g. the model: key) during
    structure validation. The dev-facing `check` command defaults it on so a Claude Code
    skill validates as itself; packaging stays strict (upload/API compatibility).
    """
    from scripts.quick_validate import validate_skill
    from scripts.skill_ir import Skill
    from scripts.lint import lint
    from scripts.static_analysis import analyze
    from scripts.semantic_analysis import semantic_analyze
    from scripts.review_gate import analyze as review, review_applies
    from scripts.dependency_graph import SkillGraph
    valid, message = validate_skill(target, claude_code=claude_code)
    rows: list[dict] = [{'check':'structure','status':'passed' if valid else 'failed','message':message}]
    if not valid:
        return rows
    skill=Skill.from_path(target)
    for name,fn in [('lint',lint),('static',analyze),('semantic',semantic_analyze),('review',review)]:
        if name=='review' and not review_applies(skill):
            rows.append({'check':name,'status':'skipped','message':'Independent review process not declared by this skill.'})
            continue
        findings=fn(skill)
        rows.append({'check':name,'status':'failed' if any(f.severity=='error' for f in findings) else 'passed',
                     'message':f'{len(findings)} finding(s)',
                     'findings':[{'severity':f.severity,'rule':f.rule,'message':f.message} for f in findings]})
    graph=SkillGraph(skill);graph.build()
    # The static analyzer distinguishes runtime artifacts from dependencies;
    # quick_validate checks the declared dependencies. Graph cycles add a check.
    cycles=graph.detect_cycles()
    rows.append({'check':'dependencies','status':'failed' if cycles else 'passed',
                 'message':f'{len(graph.nodes)} nodes; {len(cycles)} cycles; declared paths checked by structure validation.'})
    return rows


def _hooks_dir():
    """Resolve Git's hook directory for the working tree the user invoked bsc from.

    Worktrees, submodules, and core.hooksPath are honored. The toolkit checkout
    (ROOT) is not used: `hooks install` must land in the repository being committed.
    """
    repo = Path.cwd()
    try:
        hooks = subprocess.check_output(
            ['git', 'rev-parse', '--git-path', 'hooks'], cwd=repo,
            text=True, stderr=subprocess.PIPE,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise InputError('Cannot resolve Git hooks directory; check the Git checkout.') from exc
    return (repo / hooks).resolve()


_HOOK_TOOLKIT_MARKER = 'BSC_TOOLKIT=""'


def _shell_double_quoted(value: str) -> str:
    """Quote a value so a double-quoted shell assignment treats it as literal text."""
    escaped = (
        value.replace('\\', '\\\\')
        .replace('"', '\\"')
        .replace('$', '\\$')
        .replace('`', '\\`')
    )
    return '"' + escaped + '"'


def _render_hook(src: Path) -> str:
    """Return the hook source with the absolute toolkit path filled in."""
    text = src.read_text(encoding='utf-8')
    if _HOOK_TOOLKIT_MARKER not in text:
        raise InputError(f'Hook template is missing {_HOOK_TOOLKIT_MARKER}')
    toolkit = TOOLKIT.resolve().as_posix()
    quoted = _shell_double_quoted(toolkit)
    return text.replace(_HOOK_TOOLKIT_MARKER, f'BSC_TOOLKIT={quoted}', 1)


def doctor():
    rows=[]
    rows.append({'check':'python','status':'passed' if sys.version_info >= (3,12) else 'failed',
                 'message':sys.version.split()[0], 'remedy':'Use Python 3.12 or newer; 3.12 is the tested baseline.'})
    available=importlib.util.find_spec('yaml') is not None
    rows.append({'check':'PyYAML','status':'passed' if available else 'failed',
                 'message':'Available' if available else 'Missing','remedy':f'Run {sys.executable} -m pip install -r "{ROOT / "requirements.txt"}"'})
    from scripts.claude_process import claude_command, run_process, missing_eval_flags
    try:
        cmd=claude_command('--version')
        info=run_process(cmd,'',cwd=ROOT,timeout=15)
        if info.returncode!=0 or info.timed_out:
            raise OSError('Claude version check failed')
        rows.append({'check':'claude','status':'passed','message':info.stdout.strip()})
        try:
            help_result=run_process(claude_command('--help'),'',cwd=ROOT,timeout=15)
            if help_result.returncode!=0 or help_result.timed_out or help_result.transport_error:
                raise OSError('Claude --help check failed or timed out')
            missing=missing_eval_flags(help_result.stdout)
            rows.append({'check':'claude eval CLI flags','status':'failed' if missing else 'passed',
                         'message':'Missing required flags: '+', '.join(missing) if missing else 'Required evaluation flags are advertised by the installed CLI.',
                         'remedy':'Update Claude Code before live evaluation.'})
        except (OSError,ValueError) as exc:
            rows.append({'check':'claude eval CLI flags','status':'failed','message':str(exc),
                         'remedy':'Repair or update Claude Code; this check makes no model calls.'})
        for file in ['.claude-plugin/plugin.json','.claude-plugin/marketplace.json']:
            result=run_process(claude_command('plugin','validate',str(ROOT/file)),'',cwd=ROOT,timeout=20)
            rows.append({'check':file,'status':'passed' if result.returncode==0 and not result.timed_out else 'failed',
                         'message':result.stdout.strip() or result.stderr[-500:]})
    except (OSError,ValueError) as exc:
        rows.append({'check':'claude','status':'skipped','message':str(exc),'remedy':'Install Claude Code before live evaluation; local checks remain available.'})
        for file in ['.claude-plugin/plugin.json','.claude-plugin/marketplace.json']:
            data=json.loads((ROOT/file).read_text(encoding='utf-8'))
            rows.append({'check':file,'status':'passed' if data.get('name') else 'failed',
                         'message':'JSON checked locally; Claude schema validation skipped.'})
    rows.append({'check':'authentication and billing','status':'skipped',
                 'message':'No model calls or account-setting changes. Confirm subscription and overage settings before --live.'})
    try:
        hook_dest = _hooks_dir() / 'pre-commit'
    except InputError as exc:
        rows.append({'check': 'pre-commit hook', 'status': 'skipped',
                     'message': str(exc)})
        return rows
    if not hook_dest.is_file():
        rows.append({'check': 'pre-commit hook', 'status': 'skipped',
                     'message': 'Not installed.',
                     'remedy': 'Run: python bsc.py hooks install'})
    else:
        rows.append({'check': 'pre-commit hook', 'status': 'passed',
                     'message': 'Installed.'})
    return rows


def _install_hooks(result):
    """Install scripts/hooks/pre-commit into the current repo's hook directory."""
    import stat as _stat
    src = TOOLKIT / 'scripts' / 'hooks' / 'pre-commit'
    if not src.is_file():
        result['checks'].append({'check': 'hooks', 'status': 'failed',
                                  'message': f'Source hook not found: {src}'})
        return 1
    try:
        rendered = _render_hook(src)
        git_hooks = _hooks_dir()
        git_hooks.mkdir(parents=True, exist_ok=True)
    except (InputError, OSError) as exc:
        result['checks'].append({'check': 'hooks', 'status': 'failed',
                                  'message': str(exc)})
        return 1
    dest = git_hooks / 'pre-commit'
    # Replace a symlink in place. write_bytes would follow it and overwrite the target.
    if dest.is_symlink() or dest.exists():
        dest.unlink()
    dest.write_bytes(rendered.encode('utf-8'))
    dest.chmod(dest.stat().st_mode | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH)
    result['checks'].append({'check': 'hooks', 'status': 'passed',
                              'message': f'Hook installed: {dest}'})
    return 0


_CMD_HELP = {
    'doctor':  'Check that your environment is ready (Python, Claude Code, billing)',
    'new':     'Scaffold a new skill from an example template',
    'check':   'Validate a skill folder: structure, lint, and review',
    'eval':    'Test whether the skill loads at the right time (and optionally how well it performs)',
    'package': 'Bundle the skill into a .skill file for sharing or upload',
    'compare': 'Compare two eval result files to see if a change improved the skill',
    'hooks':   'Install a pre-commit check that runs validation before each commit',
}
_CMD_DESC = {
    'doctor':  'Runs five checks: Python version, PyYAML, Claude Code, plugin manifests, and billing reminder. Fix any failures before running eval --live.',
    'new':     'Copies the release-notes example into a new skill folder with the name you provide. Edit the scaffolded SKILL.md, then run check.',
    'check':   'Runs structure validation, lint, static analysis, and (if applicable) the independent review gate. Fix any "failed" items before packaging.',
    'eval':    'Without --live: estimates cost and shows the test cases. With --live: sends real Claude calls and reports how often the skill loads on each test prompt.',
    'package': 'Validates the skill one final time and writes a .skill zip that Claude Code can install.',
    'compare': 'Loads two eval result JSON files and reports which queries changed, the aggregate delta, and whether the candidate is better or worse.',
    'hooks':   'Writes scripts/hooks/pre-commit into the .git/hooks directory of the current repository.',
}
_CMD_HELP.update({'inspect': 'Disassemble a local skill directory or .skill pack without executing it',
                  'improve': 'Plan or measure improvements in an isolated candidate tree',
                  'learn': 'Study an external skill against a named framework gap'})
_CMD_DESC.update({'inspect': 'Report observed strengths, inferred intent, gaps, and untested behavior from captured source bytes.',
                  'improve': 'Preview by default; --live evaluates reviewed text tasks and proposes bounded candidate edits without changing the original.',
                  'learn': 'Generate technique hypotheses for a named gap. Adoption requires measured candidate evidence; source instructions remain untrusted.'})


def build_parser():
    parser=Parser(description=__doc__)
    parser.add_argument('--version',action='version',version=VERSION)
    sub=parser.add_subparsers(dest='command',required=True,parser_class=Parser)
    for name in ('doctor','new','check','eval','package','compare','hooks','inspect','improve','learn'):
        p=sub.add_parser(name,help=_CMD_HELP[name],description=_CMD_DESC[name])
        p.add_argument('--runs-dir',type=Path,default=Path('runs'),help='Directory where run reports are saved (default: runs/)')
        if name=='new':
            p.add_argument('name',nargs='?',metavar='SKILL_NAME',help='Name for the new skill folder; omit with --from-spec')
            p.add_argument('--archetype',help='Specialty generator (unknown explicit names are errors)')
            p.add_argument('--from-spec',type=Path,help='Generate from a complete spec.yaml; do not combine with name/archetype')
            p.add_argument('--example',choices=['release-notes'],default='release-notes',
                           help='Example template to copy (default: release-notes)')
            p.add_argument('--output',type=Path,default=Path('.'),help='Parent directory for the new skill (default: current directory)')
        elif name not in ('doctor','compare','hooks'):
            p.add_argument('path',type=Path,metavar='SKILL_PATH',help='Path to the skill folder')
        if name=='compare':
            p.add_argument('--candidate',type=Path,required=True,
                           help='Eval result JSON from the candidate run (skill under test)')
            p.add_argument('--baseline',type=Path,required=True,
                           help='Eval result JSON from the baseline run (no-skill or prior version)')
        if name=='hooks':
            p.add_argument('action', choices=['install'],
                           help="'install' writes scripts/hooks/pre-commit into the current repository's Git hook directory")
        if name=='check':
            p.add_argument('--strict',action='store_true',
                           help='Validate without Claude Code extensions (upload/API-compat); rejects the model: key')
        if name=='inspect':
            p.add_argument('--profile',choices=['external','toolkit'],default='external')
        if name in ('improve','learn'):
            p.add_argument('--suite',type=Path,help='Frozen independently reviewed JSON acceptance suite')
            p.add_argument('--live',action='store_true',help='Explicitly permit charged model invocations after reviewing the preview')
            p.add_argument('--model',help='Executor/generation model identifier')
            p.add_argument('--max-calls',type=int,default=100)
            p.add_argument('--max-iterations',type=int,default=3)
        if name=='learn':
            p.add_argument('--gap',type=Path,required=True,help='JSON named gap: id, description, criterion')
            p.add_argument('--target',type=Path,required=True,help='Target skill root, or framework repository root')
        if name=='package':
            p.add_argument('--output',type=Path,default=Path('dist'),
                           help='Directory to write the .skill archive (default: dist/)')
        if name=='eval':
            p.add_argument('--live',action='store_true',
                           help='Send real Claude API calls; without this flag the command previews cost and skips model calls')
            p.add_argument('--model',help='Claude model for this run, e.g. haiku, sonnet, opus')
            p.add_argument('--models',help='Comma-separated models to run the trigger eval on, e.g. haiku,sonnet,opus')
            p.add_argument('--workers',type=int,default=1,
                           help='Parallel Claude calls per test case (default: 1)')
            p.add_argument('--runs',type=int,default=1,
                           help='Times to run each test case; more runs = more reliable results at higher cost (default: 1)')
            p.add_argument('--retries',type=int,default=0,
                           help='Extra retry attempts for a failed call before marking it failed (default: 0)')
            p.add_argument('--timeout',type=float,default=60,
                           help='Seconds to wait for each Claude call (default: 60)')
            p.add_argument('--max-calls',type=int,default=20,
                           help='Hard cap on total Claude API calls for this run; prevents runaway cost (default: 20)')
            p.add_argument('--threshold',type=float,default=0.5,
                           help='Fraction of runs that must trigger for a test case to pass, 0-1 (default: 0.5)')
            p.add_argument('--save-transcripts',action='store_true',
                           help='Write full Claude transcripts to files in the run directory')
            p.add_argument('--grade-transcript',type=Path,
                           help='Score a saved transcript against expected behavior instead of making new calls')
            p.add_argument('--outputs-dir',type=Path,
                           help='Directory of output files to grade (use with --grade-transcript)')
            p.add_argument('--behavior-case',
                           help='Exact prompt of the expected_behavior.yaml case to grade; required when the file has multiple cases')
            p.add_argument('--grade-timeout',type=float,default=600,
                           help='Timeout in seconds for the grading call (default: 600)')
            p.add_argument('--baseline',type=Path,
                           help='Prior eval result JSON to compare candidate results against')
    return parser


def write_report(run, result):
    (run/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=[f'# {result["command"]}: {result["status"].upper()}', '',
           f'Better Skill Creator {VERSION} | {result["created_at"]}', '', result['next_action'], '']
    if result.get('sample_size_caution'):
        lines += [f'> **Caution:** {result["sample_size_caution"]}', '']
    for field in ('inspection', 'improvement', 'learning'):
        if field in result:
            lines += ['', '## ' + field.title(), '', '```json',
                      json.dumps(result[field], ensure_ascii=False, indent=2), '```']
    for row in result.get('checks',[]):
        lines.append(f'- **{row["check"]} -{row["status"]}:** {row.get("message", "")}')
        if row.get('status')=='failed' and row.get('remedy'):
            lines.append('  '+row['remedy'])
        for f in row.get('findings',[]):
            lines.append(f'  - {f["severity"]}: {f["message"]}')
    blocks=[('Trigger evaluation',result['trigger'])] if 'trigger' in result else []
    blocks+=[(f'Trigger evaluation: {m}',d) for m,d in result.get('trigger_by_model',{}).items()]
    for title,data in blocks:
        lines+=['',f'## {title}','',json.dumps(data['summary'])]
        for r in data['results']:
            lines.append(f'- {r["status"]}: {r["ok_runs"]}/{r["runs"]} valid runs; {r["failed_runs"]} execution failures; {r["query"]}')
    lines+=['','## Behavior grading','',result.get('behavior_status','not_tested')]
    if result.get('comparison'):
        cmp_data = result['comparison']
        lines += ['', '## Baseline comparison', '']
        if cmp_data.get('report'):
            lines += [cmp_data['report']]
    if 'excluded_files' in result:
        lines += ['', '## Files excluded by packaging policy', '']
        if result['excluded_files']:
            lines += [f'- `{name}`' for name in result['excluded_files']]
        else:
            lines.append('None.')
    if result.get('artifact'):
        lines+=['','Artifact: '+result['artifact']]
    if result.get('repairs'):
        lines+=['','Changes made to the packaging copy only:',*[f'- {x}' for x in result['repairs']]]
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main(argv=None):
    """Run a CLI subcommand, write its reports, and return its exit status."""
    try:
        args=build_parser().parse_args(argv)
    except InputError as exc:
        print(f'Input error: {exc}\nRun python bsc.py --help.',file=sys.stderr);return 1
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')  # type: ignore[attr-defined]
    run=args.runs_dir.resolve()/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])
    if args.command in ('inspect','improve','learn'):
        protected=[args.path]
        if args.command=='learn':
            target=args.target
            if (target/'skills/skill-creator/SKILL.md').is_file():
                target=target/'skills/skill-creator'
            protected.append(target)
        if any(path.is_dir() and run.is_relative_to(path.resolve()) for path in protected):
            print('Input error: write reports outside source and target skill directories.',file=sys.stderr)
            return 1
    try:
        run.mkdir(parents=True)
    except OSError as exc:
        print(f'Cannot create report directory {run}: {exc}',file=sys.stderr);return 1
    result={'schema_version':1,'version':VERSION,'command':args.command,'created_at':datetime.now(timezone.utc).isoformat(),
            'status':'passed','checks':[],'behavior_status':'not_tested','next_action':'Read the report for details.'}
    code=0
    try:
        if args.command=='doctor':
            result['checks']=doctor()
            code=1 if any(x['status']=='failed' for x in result['checks']) else 0
            result['next_action']='Fix failed prerequisites; otherwise create the release-notes example. Skipped authentication is not live readiness.'
        elif args.command=='hooks':
            if args.action=='install':
                code=_install_hooks(result) or 0
                result['next_action']='Hook installed. Use git commit to trigger it; bypass with --no-verify.'
            else:
                raise InputError(f'Unknown hooks action: {args.action}')
        else:
            if sys.version_info<(3,12) or importlib.util.find_spec('yaml') is None:
                raise InputError('Run doctor and fix Python/PyYAML prerequisites first.')
            if args.command=='new':
                if args.from_spec or args.archetype:
                    from generators import registry, scaffold_from_spec
                    if args.from_spec:
                        if args.name or args.archetype:
                            raise InputError('--from-spec cannot be combined with a name or --archetype.')
                        generated=scaffold_from_spec(args.from_spec,args.output)
                    else:
                        if not args.name:
                            raise InputError('Supply a skill name with --archetype.')
                        generated=registry.for_archetype(args.archetype).scaffold(args.name,
                            f'TODO: describe what {args.name} does, when it triggers, and its boundaries.',args.output)
                    result['artifact']=str(generated.skill_path)
                    result['scaffold_status']='incomplete'
                    result['next_action']='Author placeholders and independently review proposed tests before evaluation or packaging.'
                    write_report(run,result)
                    print(f'new: scaffold created; not release ready\nReport: {run / "report.md"}')
                    return 0
                if not args.name:
                    raise InputError('Supply a skill name or --from-spec.')
                if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',args.name) or len(args.name)>64:
                    raise InputError('Use a skill name of up to 64 lowercase letters, digits, and single hyphens.')
                target=(args.output/args.name).resolve()
                try:
                    target.mkdir(parents=True,exist_ok=False)
                except FileExistsError:
                    raise InputError(f'Directory already exists: {target}. Choose a different name or parent directory.')
                try:
                    shutil.copytree(ROOT/'examples/release-notes',target,dirs_exist_ok=True)
                    p=target/'SKILL.md'
                    p.write_text(p.read_text(encoding='utf-8').replace('name: release-note-draft','name: '+args.name),encoding='utf-8')
                except Exception:
                    shutil.rmtree(target,ignore_errors=True);raise
                result['artifact']=str(target);result['checks']=checks(target)
                result['next_action']=f'Edit {target / "SKILL.md"}, then run check on this directory.'
            elif args.command in ('inspect','improve','learn'):
                if args.command=='inspect':
                    from scripts.inspect_skill import inspect_skill
                    report=inspect_skill(args.path,profile=args.profile)
                    result['inspection']=report
                    code=0 if report['status']=='passed' else 1
                    result['next_action']='Read observed findings, inferred intent, and untested behavior separately.'
                elif args.command=='improve':
                    from scripts.improve_skill import improve_skill
                    report=improve_skill(args.path,args.suite,output=run/'candidate-run',live=args.live,
                                         model=args.model,max_calls=args.max_calls,max_iterations=args.max_iterations)
                    result['improvement']=report
                    code=1 if report['status'] in ('failed','incomplete') else 0
                    result['next_action']='Review the candidate diff and measured evidence. The original skill was not modified.'
                else:
                    from scripts.learn_from_skill import learn_from_skill
                    report=learn_from_skill(args.path,args.gap,args.target,live=args.live,model=args.model,max_calls=args.max_calls)
                    result['learning']=report
                    code=1 if report['status'] in ('failed','incomplete') else 0
                    if (args.suite and code==0 and report.get('source',{}).get('license')
                            and (not args.live or (report.get('extraction',{}).get('status')=='completed'
                                                 and report.get('hypotheses')))):
                        from scripts.improve_skill import improve_skill
                        remaining=args.max_calls-report.get('call_budget',{}).get('used',0)
                        if remaining<1:
                            raise InputError('Technique extraction exhausted the shared call budget; no candidate calls were made.')
                        target=args.target
                        if not (target/'SKILL.md').is_file() and (target/'skills/skill-creator/SKILL.md').is_file():
                            target=target/'skills/skill-creator'
                        result['improvement']=improve_skill(target,args.suite,output=run/'candidate-run',live=args.live,
                            model=args.model,max_calls=remaining,max_iterations=args.max_iterations,
                            proposal_context={key: report[key] for key in ('source','gap','hypotheses')})
                        result['shared_call_budget']={'limit':args.max_calls,
                            'used':report.get('call_budget',{}).get('used',0)+result['improvement'].get('call_budget',{}).get('used',0)}
                        code=1 if result['improvement']['status']=='incomplete' else code
                    result['next_action']='Technique hypotheses are pending evidence; review provenance, license, and a tested candidate before adoption.'
            elif args.command=='compare':
                from scripts.compare_eval import compare_main, comparison_summary
                cand_path=args.candidate.resolve()
                base_path=args.baseline.resolve()
                for p_arg,label in [(cand_path,'--candidate'),(base_path,'--baseline')]:
                    if not p_arg.is_file():
                        raise InputError(f'{label} file not found: {p_arg}')
                comparison,compare_code=compare_main(cand_path,base_path)
                print(json.dumps(comparison,ensure_ascii=False,indent=2),flush=True)
                if comparison.get('report'):
                    print(comparison['report'],flush=True)
                result['comparison']=comparison
                first_line=(comparison.get('report') or '').split('\n')[0]
                comparison_error=comparison.get('error') or '; '.join(comparison.get('errors') or [])
                result['next_action']=first_line or comparison_error or 'Comparison complete.'
                result['checks']=[{'check':'comparison','status':'passed' if compare_code==0 else 'failed',
                                   'message':comparison_error or comparison_summary(comparison)}]
                code=compare_code
            else:
                target=args.path.resolve()
                if not (target/'SKILL.md').is_file():
                    raise InputError('Target must be a skill directory containing SKILL.md.')
                source_files={}
                if args.command=='package':
                    from scripts.file_policy import excluded_paths, snapshot
                    source_files=snapshot(target,review=True)
                    if 'SKILL.md' not in source_files:
                        raise InputError('Target must be a skill directory containing SKILL.md.')
                    result['excluded_files']=excluded_paths(target)
                result['target']=str(target)
                result['source_sha256']=hashlib.sha256(source_files['SKILL.md'].data if args.command=='package' else (target/'SKILL.md').read_bytes()).hexdigest()
                if args.command=='check':
                    result['checks']=checks(target,claude_code=not args.strict)
                    result['next_action']=_check_next_action(result['checks'])
                elif args.command=='package':
                    from scripts.package_skill import _package_snapshot as package_skill
                    from scripts.file_policy import snapshot, copy_snapshot
                    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
                    dest=out/(target.name+'.skill')
                    if dest.exists():
                        raise InputError(f'Archive already exists: {dest}. Choose another output directory.')
                    before={name:hashlib.sha256(item.data).hexdigest() for name,item in source_files.items() if name!='review.yaml'}
                    with tempfile.TemporaryDirectory(prefix='bsc-package-') as tmp:
                        copy=Path(tmp)/target.name
                        copy_snapshot(source_files,copy)
                        with contextlib.redirect_stdout(io.StringIO()) as output:
                            artifact=package_skill(copy,Path(tmp)/'out')
                        result['checks']=checks(copy)
                        after=fingerprint(copy)
                        result['repairs']=[p for p in sorted(set(before)|set(after)) if before.get(p)!=after.get(p)]
                        artifact_bytes = b""
                        if not artifact:
                            result['status']='failed';code=2
                            result['next_action']='Fix packaging errors shown in the report and retry.'
                            result['packager_output']=output.getvalue()
                        else:
                            artifact_bytes=Path(artifact).read_bytes()
                            result['artifact_sha256']=hashlib.sha256(artifact_bytes).hexdigest()
                            result['next_action']='Inspect the archive and any repairs listed below; the original skill was not modified.'
                    if fingerprint(target)!=before:
                        raise RuntimeError('Source changed during packaging; inspect concurrent changes before accepting the archive.')
                    if result.get('artifact_sha256') and code==0:
                        with dest.open('xb') as f:
                            f.write(artifact_bytes)
                        result['artifact']=str(dest)
                else:
                    from scripts.tests_loader import load_trigger_suite
                    from scripts.run_eval import run_eval,validate_options,sample_size_caution
                    from scripts.claude_process import model_args
                    from scripts.skill_ir import Skill as _Skill
                    cases=load_trigger_suite(target/'tests')
                    _skill=_Skill.from_path(target)
                    skill_name=_skill.name or target.name
                    validate_options(args.workers,args.timeout,args.runs,args.threshold,args.retries)
                    if args.models and args.model:
                        raise InputError('Use --model or --models, not both.')
                    models=[m.strip() for m in args.models.split(',') if m.strip()] if args.models else [args.model]
                    if args.models and not models:
                        raise InputError('--models needs at least one model name.')
                    if len(models) != len(set(models)):
                        raise InputError('--models must not contain duplicate model names.')
                    if args.grade_transcript and len(models) != 1:
                        raise InputError('Grading accepts one model. Use --model, or pass exactly one name to --models.')
                    base_path = None
                    baseline_models = None
                    if args.baseline:
                        base_path = args.baseline.resolve()
                        if not base_path.is_file():
                            raise InputError(f'--baseline file not found: {base_path}')
                        from scripts.compare_eval import validate_baseline
                        try:
                            baseline_models = validate_baseline(base_path, models, skill_name=skill_name, cases=cases,
                                                                trigger_threshold=args.threshold)
                        except Exception as exc:
                            raise InputError(f'Invalid baseline file: {exc}') from exc
                    caution = sample_size_caution(args.runs)
                    if caution:
                        result['sample_size_caution'] = caution
                        print(f'[CAUTION] {caution}', flush=True)
                    for m in models:
                        model_args(m)
                    if not cases:
                        raise InputError('Add positive and negative YAML cases under tests/.')
                    calls=(1+len(cases)*args.runs*(args.retries+1))*len(models)+(1 if args.grade_transcript else 0)
                    if args.max_calls<1 or calls>args.max_calls:
                        raise InputError(f'At most {calls} calls requested; --max-calls is {args.max_calls}. Reduce the tests/repetitions or explicitly raise the limit.')
                    result.update({'max_calls':calls,'live':args.live,'test_count':len(cases)})
                    result['checks']=[{'check':'test inputs','status':'passed','message':f'{len(cases)} cases; at most {calls} calls, {args.workers} worker(s), {args.retries} retries.'}]
                    print(result['checks'][0]['message'],flush=True)
                    if not args.live:
                        result['status']='preview'
                        if base_path is not None:
                            result['checks'].append({'check':'baseline input','status':'passed','message':f'Baseline result valid for comparison: {base_path.name}'})
                        result['next_action']='No model calls made. Verify account allowance and paid-overage settings, then add --live if you want to run these checks.'
                    else:
                        skill_desc=_skill.description or ''
                        from scripts.call_budget import CallBudget
                        budget=CallBudget(args.max_calls)
                        by_model={}
                        for m in models:
                            tdir=None
                            if args.save_transcripts:
                                safe_m=re.sub(r'[<>:"/\\|?*]','-',m or 'default')
                                tdir=run/'transcripts'/safe_m if len(models)>1 else run/'transcripts'
                            by_model[m or 'default']=run_eval(cases,skill_name,skill_desc,args.workers,args.timeout,args.runs,args.threshold,m,
                                      max_retries=args.retries,max_calls=args.max_calls,transcript_dir=tdir,budget=budget)
                        if len(models)==1:
                            result['trigger']=next(iter(by_model.values()))
                        else:
                            result['trigger_by_model']=by_model
                        summaries=[d['summary'] for d in by_model.values()]
                        code=1 if any(x['infrastructure_failed'] for x in summaries) else 2 if any(x['failed'] for x in summaries) else 0
                        if args.grade_transcript and code!=1:
                            from scripts.skill_test import grade_behavior
                            grade_code=grade_behavior(target,args.grade_transcript,args.outputs_dir,run/'grading.json',behavior_case=args.behavior_case,timeout=args.grade_timeout,model=models[0],budget=budget)
                            result['behavior_status']={0:'passed',1:'incomplete',2:'failed'}[grade_code]
                            code=1 if 1 in (code,grade_code) else max(code,grade_code)
                        if baseline_models is not None:
                            from scripts.compare_eval import compare_results, comparison_summary
                            cand_path=run/'candidate_eval.json'
                            candidate_data = result['trigger'] if len(models)==1 else {'trigger_by_model': by_model}
                            cand_path.write_text(json.dumps(candidate_data,ensure_ascii=False,indent=2),encoding='utf-8')
                            baseline_data = next(iter(baseline_models.values())) if len(models)==1 else {'trigger_by_model': baseline_models}
                            comparison,compare_code=compare_results(candidate_data, baseline_data)
                            if comparison.get('report'):
                                print(comparison['report'],flush=True)
                            result['comparison']=comparison
                            comp_msg=comparison.get('error') or '; '.join(comparison.get('errors') or []) or comparison_summary(comparison)
                            result['checks'].append({
                                'check':'comparison',
                                'status':'passed' if compare_code==0 else 'failed',
                                'message':comp_msg,
                            })
                            if compare_code!=0:
                                code=1
                        result['call_budget']=budget.report()
                        result['attempt_usage']=budget.usage_report()
                        result['next_action']='Inspect trigger, behavior, and baseline comparison results separately.' if args.baseline else 'Inspect trigger and behavior results separately. Resolve incomplete runs before tuning descriptions.'
            if any(r['status']=='failed' for r in result['checks']) and code==0:
                code=2
    except InputError as exc:
        code=1
        result['error']=str(exc)
        detail=str(exc).strip()
        if detail and detail[-1] not in '.!?':
            detail += '.'
        if detail:
            detail += ' '
        result['next_action']=f'InputError: {detail}Correct this issue and retry.'
    except Exception as exc:
        code=1;result['error']=str(exc);result['next_action']=_failure_next_action(exc)
    if code:
        result['status']='incomplete' if code==1 else 'failed'
    result['exit_code']=code
    write_report(run,result)
    print(f'{args.command}: {result["status"].upper()}\n{result["next_action"]}\nReport: {run / "report.md"}')
    return code


if __name__=='__main__':
    sys.exit(main())
