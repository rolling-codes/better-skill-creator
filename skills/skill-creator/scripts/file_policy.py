"""File selection and bounded, link-free snapshots for packaging and review.

On POSIX, traversal is anchored to directory descriptors with O_NOFOLLOW so a
concurrent symlink swap cannot redirect a read. Other platforms reject links and
junctions and check file identity; do not mutate a source tree during a snapshot.
Traversal admits at most 20,000 encountered entries and 64 path components,
including empty files/directories and entries excluded by policy. Excluded
directories are counted once and never descended into. Limits raise ValueError.
"""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import unicodedata
from urllib.parse import unquote

EXCLUDED_DIRS = {'.git', '.hg', '.svn', '.venv', 'venv', 'node_modules',
                 '__pycache__', '.pytest_cache', '.pytest-tmp', 'runs', 'dist', '.ssh', '.aws', '.azure', '.gnupg', '.kube'}
CREDENTIAL_DIRS = {'.ssh', '.aws', '.azure', '.gnupg', '.kube'}
SECRET_PATTERNS = ('.env', '.env.*', '*.pem', '*.key', 'id_rsa*', 'id_ed25519*',
                   '.npmrc', '.pypirc', '.netrc', 'credentials', 'credentials*.json', 'secrets.*',
                   '*.pfx', '*.p12', '*.jks', '*.keystore', 'id_dsa*', 'id_ecdsa*', '.git-credentials')
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TREE_BYTES = 100 * 1024 * 1024
MAX_SOURCE_ENTRIES = 20_000
MAX_SOURCE_DEPTH = 64
_PROTOCOL_RELATIVE_HOST = re.compile(
    r'(?=[A-Za-z0-9.-]*[A-Za-z])[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+\.?$'
)
_URI_SCHEME = re.compile(r'^[a-z][a-z0-9+.-]*://', re.I)


@dataclass
class _TraversalBudget:
    entries: int = 0

    def scan(self, directory: Path | int, relative: Path) -> list[os.DirEntry[str]]:
        """Bound iteration globally before materializing or sorting a directory."""
        found = []
        with os.scandir(directory) as entries:
            for entry in entries:
                self.entries += 1
                if self.entries > MAX_SOURCE_ENTRIES:
                    raise ValueError(f'Skill source exceeds {MAX_SOURCE_ENTRIES} entries')
                if len(relative.parts) + 1 > MAX_SOURCE_DEPTH:
                    raise ValueError(f'Skill source exceeds depth {MAX_SOURCE_DEPTH}')
                found.append(entry)
        return sorted(found, key=lambda item: item.name)


def validate_source_name(name: str) -> None:
    """Reject names that escape or acquire special meaning on another platform.

    Archives created on POSIX are also installed on Windows, where backslashes
    separate directories and colons select drives or alternate data streams.
    Check the original spelling before pathlib can discard dot components.
    """
    parts = name.split('/')
    reserved = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'}
    reserved.update(f'{prefix}{digit}' for prefix in ('com', 'lpt')
                    for digit in '123456789¹²³')
    for part in parts:
        if (not part or part in {'.', '..'} or part.endswith(('.', ' '))
                or any(ch in '\\:<>"|?*' or ord(ch) < 32 for ch in part)
                or part.split('.')[0].rstrip(' ').casefold() in reserved):
            raise ValueError(f'Unsafe portable source path: {name!r}')


def defensive_path(reference: str) -> str:
    """Produce a security-only path view; never use this spelling to read files.

    Percent decoding and Unicode folding are repeated to a fixed point. Separator
    lookalikes and invisible marks cannot disguise parent components. The literal
    path is checked separately so normalization never authorizes an unsafe read.
    """
    text = reference.strip()
    for _ in range(len(text) + 1):
        folded = unicodedata.normalize('NFKC', unquote(text))
        folded = ''.join(ch for ch in folded if unicodedata.category(ch) not in {'Cf', 'Mn'})
        folded = folded.translate(str.maketrans({'\\': '/', '\u2215': '/', '\u2044': '/', '\u29f8': '/'}))
        if folded == text:
            return text
        text = folded
    raise ValueError('Reference normalization did not converge')


def is_protocol_relative_url(reference: str) -> bool:
    """True for ``//host/path`` network URLs, not ``///`` roots or ``//../`` escapes.

    Classified on the *literal* spelling: only a reference that starts with ``//``
    qualifies, so ``\\\\server\\share`` UNC paths and encoded ``/%2f...`` forms
    (which ``defensive_path`` would fold to ``//``) stay local. The host must look
    like a DNS name (a letter and at least one dot) once any ``:port`` and
    ``?query`` / ``#fragment`` are stripped; empty authority, parent segments, and
    ``//.aws/...`` stay local. Only path segments — not query text — are scanned
    for ``.`` / ``..``.
    """
    raw = reference.strip()
    if not raw.startswith('//') or raw.startswith('///'):
        return False
    view = defensive_path(reference)
    if not view.startswith('//') or view.startswith('///'):
        return False
    authority, _, remainder = view[2:].partition('/')
    host = authority.split('?', 1)[0].split('#', 1)[0].split(':', 1)[0]
    if not host:
        return False
    path_only = remainder.split('?', 1)[0].split('#', 1)[0]
    if any(seg in {'.', '..'} for seg in path_only.split('/') if seg):
        return False
    return _PROTOCOL_RELATIVE_HOST.fullmatch(host) is not None


def is_external_reference(reference: str) -> bool:
    """True for Markdown anchors, ``scheme://`` URLs, and protocol-relative network URLs.

    The protocol-relative check receives the raw ``reference`` so that a folded
    UNC or percent-encoded spelling is not misread as a network URL.
    """
    view = defensive_path(reference)
    return view.startswith('#') or bool(_URI_SCHEME.match(view)) or is_protocol_relative_url(reference)


def _collapsed_posix_parts(path_text: str) -> tuple[str, ...]:
    """Drop ``.`` / root markers and resolve ``..`` lexically for exclusion matching."""
    collapsed: list[str] = []
    for part in PurePosixPath(path_text).parts:
        if part in {'.', '/', '//'}:
            continue
        if part == '..':
            if collapsed:
                collapsed.pop()
            else:
                collapsed.append('..')
            continue
        collapsed.append(part)
    return tuple(collapsed)


def reference_is_absolute(reference: str) -> bool:
    """Recognize drive-qualified and rooted paths in the defensive view on any OS."""
    text = defensive_path(reference)
    return bool(PureWindowsPath(text).anchor) or PurePosixPath(text).is_absolute()


def reference_contained(root: Path, reference: str) -> bool:
    """Check literal and defensive containment without changing legitimate filenames.

    Absolute paths inside the root remain supported for dependency/eval callers.
    Cross-platform absolute shapes and normalized parent escapes are rejected.
    """
    try:
        base = root.resolve()
        for spelling in (reference, defensive_path(reference)):
            path = Path(spelling)
            if (PureWindowsPath(spelling).anchor or PurePosixPath(spelling).is_absolute()) and not path.is_absolute():
                return False
            (base / path).resolve().relative_to(base)
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _exclusion_key(name: str) -> str:
    """Fold one path component so secret lookalikes use the same name as the real file."""
    text = unicodedata.normalize('NFKC', name).casefold()
    text = ''.join(ch for ch in text if unicodedata.category(ch) not in {'Cf', 'Mn'})
    text = text.strip()
    while text.endswith('.') or text.endswith(' '):
        text = text[:-1].rstrip()
    return text


def matching_secret_pattern(relative: Path) -> str | None:
    """Return the secret-file pattern that excludes this filename, if any.

    Directory and generated-file exclusions are not secret-name matches.
    The comparison uses the same folded filename as ``excluded``.
    """
    if not relative.parts:
        return None
    name = _exclusion_key(relative.name)
    if not name:
        return None
    bare = name[1:] if name.startswith('.') else name
    for pattern in SECRET_PATTERNS:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(bare, pattern):
            return pattern
    return None


def secret_exclusion_message(reference: str) -> str | None:
    """Sentence for a referenced path the secret-name policy will not ship.

    The reference is shown with forward slashes. ``None`` means neither the
    filename nor any directory component matches a secret-file pattern.
    Matching uses the defensive view so percent-encoded names, ``?query``, and
    ``#fragment`` still name the underlying file. ``..`` components are collapsed
    so ``.aws/../notes.md`` is not treated as a credential-store path.
    """
    shown = reference.replace('\\', '/').strip()
    if not shown or is_external_reference(shown):
        return None
    view = defensive_path(shown)
    path_text = view.split('?', 1)[0].split('#', 1)[0]
    if not path_text:
        return None
    parts = _collapsed_posix_parts(path_text)
    if not parts:
        return None
    for part in parts:
        key = _exclusion_key(part)
        if key not in EXCLUDED_DIRS:
            continue
        kind = 'a credential store' if key in CREDENTIAL_DIRS else 'an excluded directory'
        return (
            f"`{shown}` is excluded from packages because `{part}` is {kind}; "
            f"remove credentials before moving any sanitized example outside it."
        )
    pattern = matching_secret_pattern(Path(*parts))
    if pattern is None:
        return None
    return (
        f"`{shown}` is excluded from packages because its name matches "
        f"the secret-file pattern `{pattern}`; remove credentials before renaming a sanitized example."
    )


def excluded(relative: Path, *, review=False) -> bool:
    """Return whether a relative source path is excluded; review mode includes evals."""
    for part in relative.parts:
        key = _exclusion_key(part)
        if not key or key in {'.', '..'} or key in EXCLUDED_DIRS:
            return True
    if not review and relative.parts and _exclusion_key(relative.parts[0]) == 'evals':
        return True
    name = _exclusion_key(relative.name)
    if name in {'.ds_store'} or name.endswith(('.pyc', '.pyo', '.skill')):
        return True
    return matching_secret_pattern(relative) is not None


def excluded_paths(root: Path, *, review: bool = False) -> list[str]:
    """List paths the packaging policy skips, without reading file bytes.

    An excluded directory is one entry with a trailing slash and is not walked.
    Symlinks are not followed. Names keep their on-disk spelling. ``review``
    matches ``excluded``: the archive omits ``evals/`` unless review mode is set.
    """
    root = Path(root)
    found: list[str] = []
    budget = _TraversalBudget()

    def visit(directory: Path, relative: Path) -> None:
        try:
            entries = budget.scan(directory, relative)
        except OSError:
            return
        for entry in entries:
            rel = relative / entry.name
            if excluded(rel, review=review):
                suffix = '/' if entry.is_dir(follow_symlinks=False) else ''
                found.append(rel.as_posix() + suffix)
                continue
            try:
                if entry.is_symlink() or (directory / entry.name).is_junction():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    visit(directory / entry.name, rel)
            except OSError:
                continue

    visit(root, Path())
    return found


@dataclass(frozen=True)
class SourceFile:
    data: bytes
    mode: int


def snapshot(root: Path, *, review=False) -> dict[str, SourceFile]:
    """Read regular source files once; reject links, devices, and oversized input."""
    root = Path(root).resolve(strict=True)
    result = {}
    total = 0
    budget = _TraversalBudget()
    anchored = (os.name == 'posix' and os.open in os.supports_dir_fd
                and os.scandir in os.supports_fd and hasattr(os, 'O_NOFOLLOW'))

    def visit(directory, relative=Path()):
        """Collect permitted files recursively while enforcing identity and size limits."""
        nonlocal total
        for entry in budget.scan(directory, relative):
            rel = relative / entry.name
            if excluded(rel, review=review):
                continue
            validate_source_name(rel.as_posix())
            path = root / rel
            info = entry.stat(follow_symlinks=False) if anchored else os.stat(path, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or (not anchored and path.is_junction()):
                raise ValueError(f'Links are not allowed in skill sources: {rel}')
            if stat.S_ISDIR(info.st_mode):
                if anchored:
                    fd = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        visit(fd, rel)
                    finally:
                        os.close(fd)
                else:
                    visit(path, rel)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f'Not a regular source file: {rel}')
            flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
            fd = os.open(entry.name, flags, dir_fd=directory) if anchored else os.open(path, flags)
            with os.fdopen(fd, 'rb') as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise ValueError(f'Source changed while reading: {rel}')
                data = stream.read(MAX_FILE_BYTES + 1)
                if len(data) > MAX_FILE_BYTES:
                    raise ValueError(f'Source file exceeds 20 MiB: {rel}')
            total += len(data)
            if total > MAX_TREE_BYTES:
                raise ValueError('Skill source exceeds 100 MiB')
            result[rel.as_posix()] = SourceFile(data, stat.S_IMODE(opened.st_mode) & 0o777)

    if anchored:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            visit(fd)
        finally:
            os.close(fd)
    else:
        visit(root)
    return result


def source_manifest(root: Path) -> dict[str, str]:
    """Hash reviewable source bytes, omitting review.yaml to avoid hashing the record itself."""
    return {name: hashlib.sha256(item.data).hexdigest()
            for name, item in snapshot(root, review=True).items() if name != 'review.yaml'}


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value.lower())


def _is_generated_grading_artifact(root: Path, name: str) -> bool:
    """grading.json, behavior_evidence.json, and skill_test's <transcript>.grading.json reports.

    The first two are fixed generated names. A `<transcript>.grading.json` is arbitrary by nature, so
    it only counts as generated when it carries the `provenance` block grade_behavior writes: a real
    source file or fixture that merely shares the suffix stays bound to the evidence digest.
    """
    lowered = Path(name).name.lower()
    if lowered in {'grading.json', 'behavior_evidence.json'}:
        return True
    if not lowered.endswith('.grading.json'):
        return False
    try:
        data = json.loads((root / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not isinstance(data.get('summary'), dict):
        return False
    provenance = data.get('provenance')
    # The fields grade_behavior always writes. This identifies the tool's own output; it is not a
    # signature, so a file built to imitate a report is still treated as one.
    return isinstance(provenance, dict) and all(
        _is_sha256(provenance.get(key)) for key in ('transcript_sha256', 'skill_manifest_sha256'))


def behavior_manifest_digest(root: Path) -> str:
    """Bind behavioral evidence to source, excluding generated grading artifacts."""
    manifest = {name: digest for name, digest in source_manifest(root).items()
                if not _is_generated_grading_artifact(root, name)}
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def copy_snapshot(files: dict[str, SourceFile], target: Path) -> None:
    """Materialize a captured snapshot in a new private temporary directory."""
    # Validate the entire mapping before creating anything. Callers may provide
    # a mapping directly rather than the result of snapshot().
    for name in files:
        validate_source_name(name)
    target.mkdir(parents=True, exist_ok=False)
    for name, item in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(item.data)
        path.chmod(item.mode)


def package_files(files: dict[str, SourceFile]) -> dict[str, SourceFile]:
    """Optionally restrict distribution to an exact, author-supplied file list.

    The manifest cannot re-include files excluded by the shared security policy.
    """
    for name in files:
        validate_source_name(name)
    manifest_name = 'package-manifest.json'
    if manifest_name not in files:
        return files
    manifest = json.loads(files[manifest_name].data)
    names = manifest.get('files') if isinstance(manifest, dict) else None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError('package-manifest.json must contain a files list of relative filenames')
    if 'SKILL.md' not in names or any(name not in files for name in names):
        raise ValueError('Package manifest must include SKILL.md and only existing, permitted files')
    selected = set(names) | {manifest_name}
    # Keep the evidence alongside the reviewed package when present.
    if 'review.yaml' in files:
        selected.add('review.yaml')
    return {name: item for name, item in files.items() if name in selected}
