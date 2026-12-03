"""Offline, synthetic regressions for packaging credential detection."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.credential_scan import scan_credentials
from scripts.file_policy import SourceFile


def source(data: str | bytes) -> SourceFile:
    return SourceFile(data.encode('utf-8') if isinstance(data, str) else data, 0o644)


def token(kind: str) -> str:
    """Construct invalid synthetic shapes without storing complete tokens in Git."""
    values = {
        'github': 'gh' + 'p_' + 'Ab19' * 9,
        'github-fine': 'github_' + 'pat_' + 'Ab19_' * 16 + 'Ab',
        'slack': 'xox' + 'b-' + '1234567890-' * 3 + 'Ab19' * 6,
        'stripe': 'sk_' + 'live_' + 'Ab19' * 6,
        'google': 'AI' + 'za' + 'Ab19_' * 7,
        'aws': 'AK' + 'IA' + 'AB19' * 4,
        'private': '-----BEGIN ' + 'RSA PRIVATE KEY-----',
    }
    return values[kind]


@pytest.mark.parametrize('kind,category', [
    ('github', 'github-token'), ('github-fine', 'github-token'),
    ('slack', 'slack-token'), ('stripe', 'stripe-secret'),
    ('google', 'google-api-key'), ('private', 'private-key'),
])
def test_high_confidence_formats(kind: str, category: str) -> None:
    result = scan_credentials({'notes.md': source('heading\n' + token(kind))})
    assert any(f.category == category and f.line == 2 and f.confidence == 'high' for f in result.findings)
    assert not result.limit_reached


@pytest.mark.parametrize('encoding', ['utf-8-sig', 'utf-16', 'utf-32'])
def test_bom_encodings_preserve_locations(encoding: str) -> None:
    result = scan_credentials({'config.txt': source(('first\n' + token('github')).encode(encoding))})
    assert len(result.findings) == 1
    assert result.findings[0].line == 2


def test_binary_nul_and_invalid_utf8_do_not_hide_ascii() -> None:
    payload = b'\x89\x00\xff\n' + token('github').encode() + b'\x00'
    result = scan_credentials({'asset.bin': source(payload)})
    assert result.findings[0].category == 'github-token'
    assert result.findings[0].line == 2


@pytest.mark.parametrize('encoding,bom', [
    ('utf-16-be', b'\xfe\xff'), ('utf-32-be', b'\x00\x00\xfe\xff'),
])
def test_big_endian_boms(encoding: str, bom: bytes) -> None:
    data = bom + ('first\n' + token('github')).encode(encoding)
    assert scan_credentials({'config.txt': source(data)}).findings[0].line == 2


def test_line_count_includes_skipped_placeholders() -> None:
    contents = 'password = "your_api_key"\n\npassword = "a-realistic-value-123"\n'
    findings = scan_credentials({'config.txt': source(contents)}).findings
    assert [f.line for f in findings] == [3]


def test_multiple_findings_on_one_line_and_later_lines() -> None:
    contents = token('github') + ' ' + token('github') + '\n\n' + token('github')
    findings = scan_credentials({'config.txt': source(contents)}).findings
    assert [f.line for f in findings] == [1, 1, 3]


@pytest.mark.parametrize('assignment', [
    'api_key = "a-realistic-value-123"',
    '"password": "a-realistic-value-123"',
    "'access_token': 'a-realistic-value-123'",
    'TOKEN=a-realistic-value-123',
    'AWS_SECRET_ACCESS_KEY=a-realistic-value-123',
])
def test_quoted_keys_and_unquoted_values_are_advisory(assignment: str) -> None:
    findings = scan_credentials({'config.txt': source(assignment)}).findings
    assert len(findings) == 1
    assert findings[0].category == 'credential-assignment'
    assert findings[0].confidence == 'heuristic'
    assert not scan_credentials({'config.txt': source(assignment)}, high_confidence_only=True).findings


@pytest.mark.parametrize('value', [
    'changeme', 'your_api_key', '${API_TOKEN}', '$API_TOKEN', '%API_TOKEN%',
    '{{ API_TOKEN }}', '<your-token>', 'os.environ["TOKEN"]',
    'process.env.TOKEN', 'os.getenv("TOKEN")',
])
def test_exact_placeholders_and_environment_references(value: str) -> None:
    result = scan_credentials({'config.py': source('api_key = ' + repr(value))})
    assert not result.findings


def test_placeholder_words_inside_values_are_not_blanket_exemptions() -> None:
    result = scan_credentials({'config.py': source('api_key = "test-production-credential-123"')})
    assert result.findings[0].category == 'credential-assignment'


def test_access_key_identifier_alone_is_advisory() -> None:
    result = scan_credentials({'notes.md': source(token('aws'))})
    assert result.findings[0].category == 'aws-access-key-id'
    assert result.findings[0].confidence == 'heuristic'
    assert not scan_credentials({'notes.md': source(token('aws'))}, high_confidence_only=True).findings


def test_token_boundaries_reject_embedded_or_overlong_values() -> None:
    for value in ['a' + token('github'), token('github') + 'Z', token('google') + '_']:
        assert not scan_credentials({'notes.md': source(value)}).findings


def test_high_findings_precede_heuristic_cap() -> None:
    files = {'first.txt': source('password = "a-realistic-value-123"\n' * 20),
             'last.txt': source(token('github'))}
    result = scan_credentials(files, max_findings=1)
    assert result.limit_reached
    assert len(result.findings) == 1
    assert result.findings[0].confidence == 'high'
    assert result.findings[0].path == 'last.txt'


def test_cap_stops_before_reading_following_file() -> None:
    class Unreadable:
        @property
        def data(self) -> bytes:
            raise AssertionError('cap failed to stop scan')

    files = {'first.txt': source(token('github')), 'last.txt': Unreadable()}
    result = scan_credentials(files, max_findings=1)  # type: ignore[arg-type]
    assert result.limit_reached


@pytest.mark.parametrize('cap', [0, -1, 1001, True, 1.5])
def test_invalid_caps(cap: object) -> None:
    with pytest.raises(ValueError, match='max_findings'):
        scan_credentials({}, max_findings=cap)  # type: ignore[arg-type]


def test_findings_and_diagnostics_do_not_contain_matched_values() -> None:
    secret = token('github')
    name = 'untrusted\n\x1b[31m.md'
    result = scan_credentials({name: source(secret)})
    serialized = json.dumps([asdict(f) for f in result.findings])
    assert secret not in serialized
    assert secret not in repr(result)
    assert '\n' not in result.findings[0].path
    assert '\x1b' not in result.findings[0].path
    assert '\\n' in result.findings[0].path


def test_user_pragma_does_not_disable_detection() -> None:
    result = scan_credentials({'notes.md': source(token('github') + ' # pragma: allowlist secret')})
    assert result.findings[0].confidence == 'high'


def test_same_value_in_multiple_locations_is_not_silently_deduplicated() -> None:
    files = {'one.txt': source(token('github')), 'two.txt': source(token('github'))}
    assert len(scan_credentials(files).findings) == 2


def test_empty_input_completes() -> None:
    result = scan_credentials({})
    assert not result.findings
    assert not result.limit_reached


@pytest.mark.parametrize('bom', [
    b'\xef\xbb\xbf', b'\xff\xfe', b'\xfe\xff', b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff',
])
def test_forged_boms_do_not_hide_raw_ascii_tokens(bom: bytes) -> None:
    result = scan_credentials({'image.bin': source(bom + token('github').encode())}, high_confidence_only=True)
    assert len(result.findings) == 1
    assert result.findings[0].confidence == 'high'


@pytest.mark.parametrize('expression', [
    'token.strip()', 'unescape(angle.group(1))', 're.compile(r"abc")',
    'get_credential()', 'service.auth.get_token()',
])
def test_unquoted_function_expressions_are_not_literal_secrets(expression: str) -> None:
    assert not scan_credentials({'source.py': source('_PATH_TOKEN = ' + expression)}).findings


def test_quoted_call_looking_password_is_still_advisory() -> None:
    result = scan_credentials({'source.py': source('password = "service.get_password()"')})
    assert result.findings[0].confidence == 'heuristic'


@pytest.mark.parametrize('kind', ['github', 'github-fine', 'slack', 'stripe', 'google', 'aws'])
def test_provider_token_in_filename_is_redacted(kind: str) -> None:
    value = token(kind)
    result = scan_credentials({value + '.txt': source(value)})
    assert value not in repr(result)
    assert value not in json.dumps([asdict(f) for f in result.findings])
    assert '[REDACTED]' in result.findings[0].path


def test_generic_assignment_value_in_filename_is_redacted() -> None:
    value = 'a-realistic-value-123'
    result = scan_credentials({value + '.txt': source('password = "' + value + '"')})
    assert value not in repr(result)
    assert value not in json.dumps([asdict(f) for f in result.findings])
    assert result.findings[0].path == '[REDACTED].txt'


def test_later_value_redacts_earlier_finding_filename() -> None:
    earlier = 'earlier-credential-123'
    later = 'later-credential-456'
    content = f'password = "{earlier}"\npassword = "{later}"'
    result = scan_credentials({later + '.txt': source(content)})
    assert len(result.findings) == 2
    assert all(f.path == '[REDACTED].txt' for f in result.findings)
    assert later not in repr(result)


@pytest.mark.parametrize('later', ['later-credential-456', "later'quote\\control\t456"])
def test_cross_file_later_values_redact_all_diagnostics(later: str) -> None:
    files = {
        later + '.txt': source('password = "earlier-credential-123"'),
        'last.txt': source('password = "' + later + '"'),
    }
    result = scan_credentials(files)
    assert len(result.findings) == 2
    assert result.findings[0].path == '[REDACTED].txt'
    assert later not in repr(result)
    assert json.dumps(later)[1:-1] not in json.dumps([asdict(f) for f in result.findings])


def test_cap_return_also_redacts_preceding_known_values() -> None:
    later = 'later-credential-456'
    contents = 'password = "earlier-credential-123"\npassword = "' + later + '"'
    result = scan_credentials({later + '.txt': source(contents)}, max_findings=2)
    assert result.limit_reached
    assert all(f.path == '[REDACTED].txt' for f in result.findings)
