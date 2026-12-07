"""Exercise the actual shell interpreter selectors against broken launchers."""
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from posix_shell import bash_executable


@pytest.fixture(params=['hooks/pre-commit', 'validate_all.sh'])
def selector(request):
    script = Path(__file__).resolve().parents[1] / 'scripts' / request.param
    content = script.read_text(encoding='utf-8')
    start = content.index('PY=""')
    end = content.index('resolve_toolkit()' if request.param.startswith('hooks/') else 'fail=0', start)
    return content[start:end]


def run_selector(selector, first, second='working'):
    executable = shlex.quote(Path(sys.executable).as_posix())
    def function(name, mode):
        if mode == 'stub':
            body = 'printf "Python was not found" >&2; return 127'
        elif mode == 'noop':
            body = 'return 0'
        elif mode == 'old':
            code = 'import sys; sys.version_info = (3, 11); exec(sys.argv[1])'
            body = f'{executable} -c {shlex.quote(code)} "$2"'
        elif mode == 'missing-yaml':
            code = 'import sys; sys.modules["yaml"] = None; exec(sys.argv[1])'
            body = f'{executable} -c {shlex.quote(code)} "$2"'
        elif mode in ('banner', 'windows-stdio', 'marker-failure'):
            prefix = ('sys.stdout.reconfigure(newline="\\r\\n"); '
                      if mode == 'windows-stdio' else '')
            banner = 'print("environment ready"); ' if mode != 'marker-failure' else ''
            suffix = '; raise SystemExit(1)' if mode == 'marker-failure' else ''
            code = 'import sys; ' + prefix + banner + 'exec(sys.argv[1])' + suffix
            body = f'{executable} -c {shlex.quote(code)} "$2"'
        else:
            body = f'{executable} "$@"'
        return f'{name}() {{ {body}; }}\n'
    command = ('set -uo pipefail\n' + function('python3', first) + function('python', second)
               + selector + '\nprintf "selected:%s" "$PY"\n')
    return subprocess.run([bash_executable(), '-c', command], capture_output=True, text=True)


@pytest.mark.parametrize('broken', ['stub', 'noop', 'old', 'missing-yaml', 'marker-failure'])
def test_falls_back_from_unusable_python3(selector, broken):
    result = run_selector(selector, broken)
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'selected:python'


def test_prefers_working_python3(selector):
    result = run_selector(selector, 'working', 'stub')
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'selected:python3'


@pytest.mark.parametrize('working', ['banner', 'windows-stdio'])
def test_accepts_startup_banner_and_native_windows_newlines(selector, working):
    result = run_selector(selector, working, 'stub')
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'selected:python3'


def test_fails_when_neither_interpreter_is_usable(selector):
    result = run_selector(selector, 'stub', 'missing-yaml')
    assert result.returncode == 1
    assert 'Python 3.12+ with PyYAML' in result.stderr
    assert 'selected:' not in result.stdout
