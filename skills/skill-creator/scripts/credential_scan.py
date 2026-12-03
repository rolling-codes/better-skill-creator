"""Bounded, offline credential checks over captured source bytes.

Findings contain locations and categories only. This is a packaging safeguard,
not verification that a credential is live or proof that a tree has no secrets.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from collections import Counter
import json
import re
from typing import Literal

from scripts.file_policy import SourceFile

Confidence = Literal['high', 'heuristic']


@dataclass(frozen=True)
class CredentialFinding:
    category: str
    path: str
    line: int
    confidence: Confidence


@dataclass(frozen=True)
class CredentialScanResult:
    findings: tuple[CredentialFinding, ...]
    # Conservative: reaching the cap stops immediately, so completeness is unknown.
    limit_reached: bool


_HIGH_RULES = (
    ('private-key', re.compile(r'-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----')),
    ('github-token', re.compile(r'(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82})(?![A-Za-z0-9_])')),
    ('slack-token', re.compile(r'(?<![A-Za-z0-9_])xox[baprs]-[A-Za-z0-9-]{20,200}(?![A-Za-z0-9_-])')),
    ('stripe-secret', re.compile(r'(?<![A-Za-z0-9_])(?:sk|rk)_live_[A-Za-z0-9]{16,200}(?![A-Za-z0-9_])')),
    ('google-api-key', re.compile(r'(?<![A-Za-z0-9_])AIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])')),
)
_AWS_ID = re.compile(r'(?<![A-Za-z0-9_])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9_])')
_ASSIGNMENT = re.compile(
    r'''(?<![\w])['"]?(?:[A-Za-z0-9_]{0,48}[_-])?'''
    r'''(?:api[_-]?key|access[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|client[_-]?secret|secret|password|passwd|token)'''
    r'''['"]?[ \t]{0,16}[:=][ \t]{0,16}'''
    r'''(?:"(?P<double>[^"\r\n]{8,512})"|'(?P<single>[^'\r\n]{8,512})'|(?P<bare>[^\s,'";\x00]{8,512})(?![^\s,'";\x00]))''',
    re.IGNORECASE,
)
_PLACEHOLDERS = frozenset({
    'changeme', 'change_me', 'change-me', 'password', 'password123',
    'your_api_key', 'your-api-key', 'your_api_key_here', 'your_token',
    'your_password', 'replace_me', 'replace-me', 'example_key',
    'example_token', 'placeholder', 'redacted', 'not-a-real-secret',
})
_REFERENCE = re.compile(
    r'(?:\$[A-Za-z_][A-Za-z0-9_]*|\$\{[^\r\n]{1,200}\}|%[A-Za-z_][A-Za-z0-9_]*%|'
    r'\{\{[^\r\n]{1,200}\}\}|<[^<>\r\n]{1,200}>|'
    r'(?:os\.environ|os\.getenv|process\.env|environ|getenv)\b[^\r\n]{0,200})\Z'
)
_CALL = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,8}\(')


def _texts(data: bytes) -> Iterator[str]:
    """Inspect Unicode and raw ASCII so a forged BOM cannot hide binary tokens."""
    if data.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        yield data.decode('utf-32', errors='replace')
    elif data.startswith((b'\xff\xfe', b'\xfe\xff')):
        yield data.decode('utf-16', errors='replace')
    yield data.decode('utf-8-sig', errors='replace')


def _safe_path(name: str, value: str) -> str:
    """Redact credentials in filenames and prevent forged diagnostic lines."""
    name = name.replace(value, '[REDACTED]')
    for _, pattern in _HIGH_RULES:
        name = pattern.sub('[REDACTED]', name)
    name = _AWS_ID.sub('[REDACTED]', name)
    return json.dumps(name, ensure_ascii=True)[1:-1]


def _result(
    findings: list[CredentialFinding], values: set[str], limit_reached: bool,
) -> CredentialScanResult:
    """Redact every value found so far, including later and cross-file matches.

    An early stop cannot redact credentials not examined yet. The set is bounded
    by the findings cap and never escapes in the returned result.
    """
    escaped = sorted((json.dumps(value, ensure_ascii=True)[1:-1] for value in values), key=len, reverse=True)
    sanitized: list[CredentialFinding] = []
    for finding in findings:
        path = finding.path
        for value in escaped:
            path = path.replace(value, '[REDACTED]')
        sanitized.append(replace(finding, path=path))
    return CredentialScanResult(tuple(sanitized), limit_reached)


def scan_credentials(
    files: Mapping[str, SourceFile], *, max_findings: int = 100,
    high_confidence_only: bool = False,
) -> CredentialScanResult:
    """Scan snapshots without I/O, network verification, or source-controlled skips.

    High-confidence rules run across all files before advisory heuristics. The
    hard cap (1..1000) stops scanning immediately; ``limit_reached`` means callers
    must not claim the scan completed. Use ``high_confidence_only`` for packaging
    so heuristic matches cannot consume the cap before a blocking finding.
    """
    if isinstance(max_findings, bool) or not isinstance(max_findings, int) or not 1 <= max_findings <= 1000:
        raise ValueError('max_findings must be an integer between 1 and 1000')
    findings: list[CredentialFinding] = []
    values: set[str] = set()
    passes: tuple[Confidence, ...] = ('high',) if high_confidence_only else ('high', 'heuristic')
    for confidence in passes:
        for name, item in files.items():
            rules = _HIGH_RULES if confidence == 'high' else (
                ('aws-access-key-id', _AWS_ID), ('credential-assignment', _ASSIGNMENT),
            )
            seen: Counter[tuple[str, int, str]] = Counter()
            for text in _texts(item.data):
                view_counts: Counter[tuple[str, int, str]] = Counter()
                for category, pattern in rules:
                    line = 1
                    previous_start = 0
                    for match in pattern.finditer(text):
                        line += text.count('\n', previous_start, match.start())
                        previous_start = match.start()
                        value = match.group()
                        if category == 'credential-assignment':
                            value = next(value for value in match.groups() if value is not None).strip()
                            if (value.casefold() in _PLACEHOLDERS or _REFERENCE.fullmatch(value)
                                    or (match.group('bare') is not None and _CALL.match(value))):
                                continue
                        key = category, line, value
                        view_counts[key] += 1
                        if view_counts[key] <= seen[key]:
                            continue
                        values.add(value)
                        findings.append(CredentialFinding(
                            category, _safe_path(name, value), line, confidence,
                        ))
                        if len(findings) >= max_findings:
                            return _result(findings, values, True)
                seen |= view_counts
    return _result(findings, values, False)
