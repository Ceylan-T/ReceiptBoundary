"""Opt-in, bounded verification of explicitly mapped local artifact bytes."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from .audit import DIGEST, InputError, _no_constant, _read, _unique, audit


IDENTITY_FIELDS = ("run_id", "operation_id", "output_id", "effect_id")
MANIFEST_FIELDS = {"schema_version", "agent_sha256", "receipt_sha256", "entries"}
ENTRY_FIELDS = set(IDENTITY_FIELDS) | {"digest", "path"}
MAX_EXPORT_BYTES = 16 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ENTRIES = 4096
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_TOTAL_ARTIFACT_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 64 * 1024


def _check_platform():
    # Do not offer a weaker path traversal implementation on platforms that
    # lack directory-relative opens with no-follow semantics.
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NONBLOCK")
            or os.open not in os.supports_dir_fd
            or os.stat not in os.supports_dir_fd
            or os.stat not in os.supports_follow_symlinks):
        raise InputError("artifact verification requires POSIX no-follow directory-relative file access")


def _file_id(info):
    return info.st_dev, info.st_ino


def _file_state(info):
    return (_file_id(info), info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _directory(parent_fd, parts):
    """Walk components using directory descriptors, never following symlinks."""
    descriptors = [os.dup(parent_fd)]
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=descriptors[-1])
            descriptors.append(child)
        yield descriptors[-1]
        # A descriptor remains safe even if a directory is renamed, but a
        # report must not silently attribute those bytes to the changed path.
        for parent, part, child in zip(descriptors, parts, descriptors[1:]):
            try:
                current = os.stat(part, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError as exc:
                raise InputError("directory path changed during verification") from exc
            if (not stat.S_ISDIR(current.st_mode)
                    or _file_id(current) != _file_id(os.fstat(child))):
                raise InputError("directory path changed during verification")
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


@contextmanager
def _absolute_directory(path):
    """Open an explicitly supplied directory, rejecting symlink ancestors."""
    path = Path(path).absolute()
    if ".." in path.parts:
        raise InputError("explicit input paths must not contain '..'")
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with _directory(fd, path.parts[1:]) as directory:
            yield directory
    finally:
        os.close(fd)


@contextmanager
def _regular(parent_fd, name):
    before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise InputError(f"not a regular, single-link file: {name!r}")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                 dir_fd=parent_fd)
    try:
        after = os.fstat(fd)
        if _file_state(before) != _file_state(after):
            raise InputError(f"file changed while opening: {name!r}")
        yield fd, after
        try:
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise InputError(f"file path changed during verification: {name!r}") from exc
        if _file_state(after) != _file_state(current):
            raise InputError(f"file path changed during verification: {name!r}")
    finally:
        os.close(fd)


def _bounded_read(fd, info, limit, *, collect):
    if info.st_size > limit:
        raise InputError("file exceeds verification byte limit")
    chunks = []
    digest = sha256()
    length = 0
    while True:
        chunk = os.read(fd, min(CHUNK_BYTES, limit - length + 1))
        if not chunk:
            break
        length += len(chunk)
        if length > limit:
            raise InputError("file exceeds verification byte limit")
        digest.update(chunk)
        if collect:
            chunks.append(chunk)
    if length != info.st_size or _file_state(info) != _file_state(os.fstat(fd)):
        raise InputError("file changed during verification")
    return b"".join(chunks) if collect else digest.hexdigest(), length


def _read_input(path, limit, protected):
    path = Path(path).absolute()
    with _absolute_directory(path.parent) as parent:
        with _regular(parent, path.name) as (fd, info):
            identity = _file_id(info)
            if identity in protected:
                raise InputError("agent, receipt and artifact manifest must be separate files")
            protected.add(identity)
            return _bounded_read(fd, info, limit, collect=True)[0]


def _identifier(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and not any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value))


def _path_parts(value):
    # Portable, unambiguous relative paths: forward slashes, no path aliases.
    if not isinstance(value, str) or "\\" in value or ":" in value:
        raise InputError("artifact path must be an explicit relative path with forward slashes")
    parts = value.split("/")
    if (len(parts) > 64 or len(value) > 4096
            or any(not _identifier(p) or p in {".", ".."}
                   or p.endswith(".") or any(ord(c) == 127 for c in p)
                   for p in parts)):
        raise InputError("artifact path has an empty, padded or unsafe component")
    return parts


def _manifest(raw, hashes, recorded):
    try:
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                              parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"artifact manifest: {exc}") from exc
    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS:
        raise InputError("artifact manifest: unexpected or missing fields")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise InputError("artifact manifest: unsupported schema_version")
    if (manifest["agent_sha256"] != hashes["agent"]
            or manifest["receipt_sha256"] != hashes["receipt"]):
        raise InputError("artifact manifest: source file hashes do not match exact exports")
    entries = manifest["entries"]
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise InputError(f"artifact manifest: entries must be an array of at most {MAX_ENTRIES} records")
    result, paths = {}, set()
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or set(entry) != ENTRY_FIELDS:
            raise InputError(f"artifact manifest entry {number}: unexpected or missing fields")
        if not all(_identifier(entry[field]) for field in IDENTITY_FIELDS):
            raise InputError(f"artifact manifest entry {number}: invalid identity")
        key = tuple(entry[field] for field in IDENTITY_FIELDS)
        if key in result:
            raise InputError(f"artifact manifest entry {number}: duplicate effect identity")
        if key not in recorded:
            raise InputError(f"artifact manifest entry {number}: identity has no recorded receipt")
        digest = entry["digest"]
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise InputError(f"artifact manifest entry {number}: invalid SHA-256 digest")
        if digest not in {r.data["digest"] for r in recorded[key]}:
            raise InputError(f"artifact manifest entry {number}: digest does not match recorded receipt")
        path = entry["path"]
        _path_parts(path)
        if path in paths:
            raise InputError(f"artifact manifest entry {number}: duplicate artifact path")
        paths.add(path)
        result[key] = entry
    return result


def _verify(root, path, protected, seen, remaining):
    parts = _path_parts(path)
    try:
        with _directory(root, parts[:-1]) as parent:
            with _regular(parent, parts[-1]) as (fd, info):
                identity = _file_id(info)
                if identity in protected:
                    raise InputError("artifact path refers to an input export or manifest")
                if identity in seen:
                    raise InputError("multiple artifact paths refer to the same local file")
                seen.add(identity)
                digest, length = _bounded_read(fd, info,
                                               min(MAX_ARTIFACT_BYTES, remaining),
                                               collect=False)
                return "sha256:" + digest, length
    except FileNotFoundError:
        return None, 0


def audit_artifacts(agent_path, receipt_path, manifest_path, artifact_root):
    """Audit exports and verify explicitly mapped artifact bytes at audit time.

    Artifact verification never changes the collector-boundary reconciliation
    snapshots. Invalid input raises InputError or OSError; no report is returned.
    """
    _check_platform()
    if Path(artifact_root).absolute() == Path(Path(artifact_root).absolute().anchor):
        raise InputError("artifact root must be a dedicated directory, not the filesystem root")
    protected = set()
    agent_raw = _read_input(agent_path, MAX_EXPORT_BYTES, protected)
    receipt_raw = _read_input(receipt_path, MAX_EXPORT_BYTES, protected)
    manifest_raw = _read_input(manifest_path, MAX_MANIFEST_BYTES, protected)
    report = audit(agent_raw, receipt_raw)
    recorded = defaultdict(list)
    variants = defaultdict(set)
    for receipt in _read(receipt_raw, "receipt"):
        key = (*receipt.key, receipt.data["effect_id"])
        recorded[key].append(receipt)
        variants[key[-1]].add((key, receipt.data["digest"]))
    entries = _manifest(manifest_raw, report["input_sha256"], recorded)

    artifacts = []
    seen = set()
    remaining = MAX_TOTAL_ARTIFACT_BYTES
    with _absolute_directory(artifact_root) as root:
        for key, receipts in recorded.items():
            entry = entries.get(key)
            expected = entry["digest"] if entry else None
            path = entry["path"] if entry else None
            observed = None
            length = 0
            if len(variants[key[-1]]) != 1:
                status = "receipt_conflict"
            elif entry is None:
                status = "unmapped"
            else:
                observed, length = _verify(root, path, protected, seen, remaining)
                remaining -= length
                if observed is None:
                    status = "missing"
                else:
                    status = "matching" if observed == expected else "mismatched"
            artifacts.append({
                "identity": dict(zip(IDENTITY_FIELDS, key)),
                "receipt_evidence": [r.ref for r in receipts],
                "recorded_digests": sorted({r.data["digest"] for r in receipts}),
                "path": path,
                "expected_digest": expected,
                "observed_digest": observed,
                "bytes_read": length,
                "status": status,
            })
    artifact_findings = any(item["status"] != "matching" for item in artifacts)
    report["schema_version"] = 2
    report["reconciliation_has_findings"] = report["has_findings"]
    report["artifact_verification"] = {
        "scope": "audit_time_local_bytes_only",
        "manifest_sha256": sha256(manifest_raw).hexdigest(),
        "entries": artifacts,
        "has_findings": artifact_findings,
    }
    report["has_findings"] |= artifact_findings
    return report
