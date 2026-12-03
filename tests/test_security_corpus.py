"""A labeled inert corpus measures the bundled detector's supported boundaries."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/skill-creator'))
from scripts.credential_scan import scan_credentials
from scripts.file_policy import SourceFile


def corpus():
    """Construct synthetic credentials at runtime; never contact a provider."""
    github = 'gh' + 'p_' + 'Ab19' * 9
    samples = [
        ('github', github.encode(), 'high'),
        ('slack', ('xox' + 'b-' + '1234567890-' * 3 + 'Ab19' * 6).encode(), 'high'),
        ('stripe', ('sk_' + 'live_' + 'Ab19' * 6).encode(), 'high'),
        ('google', ('AI' + 'za' + 'Ab19_' * 7).encode(), 'high'),
        ('private-marker', ('-----BEGIN ' + 'RSA PRIVATE KEY-----').encode(), 'high'),
        ('aws-id-only', ('AK' + 'IA' + 'AB19' * 4).encode(), 'heuristic'),
        ('unquoted-assignment', b'PASSWORD=synthetic-credential-123', 'heuristic'),
        ('json-assignment', b'{"client_secret":"synthetic-credential-123"}', 'heuristic'),
        ('hash', b'sha256 = ' + b'a' * 64, None),
        ('placeholder', b'api_key = "your_api_key"', None),
        ('environment', b'api_key = "${API_TOKEN}"', None),
        ('function', b'token = token.strip()', None),
    ]
    samples.extend((encoding, github.encode(encoding), 'high') for encoding in ('utf-8-sig', 'utf-16', 'utf-32'))
    samples.extend((f'bom-{index}', prefix + github.encode(), 'high') for index, prefix in enumerate(
        (b'\xff\xfe', b'\xfe\xff', b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')))
    samples.append(('binary-ascii', b'\x00\xff' + github.encode() + b'\x00', 'high'))
    return samples


def test_labeled_credential_corpus_and_false_alarms():
    results = []
    for name, contents, expected in corpus():
        findings = scan_credentials({'ordinary.txt': SourceFile(contents, 0o644)}).findings
        observed = 'high' if any(item.confidence == 'high' for item in findings) else ('heuristic' if findings else None)
        results.append({'case': name, 'expected': expected, 'observed': observed})
        assert observed == expected, name
        serialized = json.dumps([{'path': f.path, 'category': f.category} for f in findings])
        assert contents.decode('utf-8', errors='replace') not in serialized
    output = os.environ.get('BSC_CORPUS_REPORT')
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'schema_version': 1, 'cases': results,
                                   'misses': 0, 'false_alarms': 0,
                                   'scope': 'Curated supported patterns; not an ecosystem recall estimate.'}, indent=2) + '\n', encoding='utf-8')
