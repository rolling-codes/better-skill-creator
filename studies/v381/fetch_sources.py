"""Reproduce pinned study snapshots; never execute upstream skill instructions."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
SOURCES = [
    ('release-notes', 'github/awesome-copilot', '248b8a4c2574212218cf6b219c9d8c6eca1eefca', 'skills/github-release',
     ['SKILL.md', 'references/commit-classification.md', 'references/semver-rules.md'], 'LICENSE'),
    ('commit-messages', 'getsentry/skills', 'a582c51ee29d0f35e6ac321340796f77d43da733', 'skills/commit', ['SKILL.md'], 'LICENSE'),
    ('status-updates', 'anthropics/skills', '6e83444ffacecd38b93d1be8381967de84a427f6', 'skills/internal-comms',
     ['SKILL.md', 'examples/3p-updates.md', 'examples/company-newsletter.md', 'examples/faq-answers.md', 'examples/general-comms.md'],
     'skills/internal-comms/LICENSE.txt'),
]


def fetch(repo: str, commit: str, path: str) -> bytes:
    return subprocess.check_output(['gh', 'api', f'repos/{repo}/contents/{path}?ref={commit}',
                                    '-H', 'Accept: application/vnd.github.raw+json'])


if __name__ == '__main__':
    for name, repo, commit, upstream, paths, license_path in SOURCES:
        for relative in paths:
            target = ROOT / name / 'original' / relative
            data = fetch(repo, commit, f'{upstream}/{relative}')
            if target.exists() and target.read_bytes() != data:
                raise SystemExit(f'Refusing changed source: {target}')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        target = ROOT / name / 'LICENSE'
        data = fetch(repo, commit, license_path)
        if target.exists() and target.read_bytes() != data:
            raise SystemExit(f'Refusing changed license: {target}')
        target.write_bytes(data)
        print(f'{name}: captured {repo}@{commit}')
