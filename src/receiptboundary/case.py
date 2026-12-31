"""Portable v1 evidence cases: exact source bytes, fixity and fresh audit."""
import argparse
import base64
import binascii
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from .audit import InputError, _unique
from .replay import MAX_EXPORT_BYTES, _load, _publish, build_bundle, enrich, render


# Four logs plus optional current telemetry, each <= 16 MiB. Encoded length
# includes base64 growth and a little headroom for the envelope.
MAX_CASE_BYTES = 112 * 1024 * 1024
HEX256 = re.compile(r"[0-9a-f]{64}")
MAX_ENCODED = 4 * ((MAX_EXPORT_BYTES + 2) // 3)


def _keys(obj, keys, label):
    if not isinstance(obj, dict) or set(obj) != keys:
        raise InputError(f"invalid {label} fields")


def _check_bytes(raw):
    if not isinstance(raw, bytes):
        raise InputError("case members must be bytes")
    if len(raw) > MAX_EXPORT_BYTES:
        raise InputError("case member exceeds 16 MiB limit")


def _blob(raw):
    _check_bytes(raw)
    return {
        "encoding": "base64",
        "byte_length": len(raw),
        "sha256": sha256(raw).hexdigest(),
        "data": base64.b64encode(raw).decode("ascii"),
    }


def _decode(blob):
    _keys(blob, {"encoding", "byte_length", "sha256", "data"}, "case member")
    if blob["encoding"] != "base64":
        raise InputError("unsupported case member encoding")
    length, digest, data = blob["byte_length"], blob["sha256"], blob["data"]
    if type(length) is not int or not 0 <= length <= MAX_EXPORT_BYTES:
        raise InputError("invalid case member byte length")
    if not isinstance(digest, str) or not HEX256.fullmatch(digest):
        raise InputError("invalid case member SHA-256")
    if not isinstance(data, str) or len(data) > MAX_ENCODED or len(data) != 4 * ((length + 2) // 3):
        raise InputError("invalid case member encoded size")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise InputError("invalid case member base64") from exc
    if base64.b64encode(raw).decode("ascii") != data:
        raise InputError("noncanonical case member base64")
    if len(raw) != length or sha256(raw).hexdigest() != digest:
        raise InputError("case member failed byte length or SHA-256 check")
    return raw


def _pair(agent, receipts, baseline_agent=None, baseline_receipts=None, otel=None):
    if (baseline_agent is None) != (baseline_receipts is None):
        raise InputError("baseline agent and receipts are a pair")
    for item in (agent, receipts, baseline_agent, baseline_receipts, otel):
        if item is not None:
            _check_bytes(item)
    _check_bytes(agent)
    _check_bytes(receipts)
    return enrich({
        "current": build_bundle(agent, receipts),
        "baseline": None if baseline_agent is None else build_bundle(baseline_agent, baseline_receipts),
    }, otel)


def _binding(*members):
    """Bind the five ordered roles, including absent slots, to this capture."""
    hashes = [sha256(raw).hexdigest() if raw is not None else None for raw in members]
    return sha256(json.dumps(["rbcase-v1", *hashes], separators=(",", ":")).encode()).hexdigest()


def pack(agent, receipts, baseline_agent=None, baseline_receipts=None, otel=None) -> bytes:
    """Build a lossless case only from replay-compatible raw input bytes.

    Stored hashes protect fixity, not authenticity. No report, filesystem path,
    artifact verification state, or rendered content is persisted.
    """
    _pair(agent, receipts, baseline_agent, baseline_receipts, otel)
    payload = {
        "schema_version": 1,
        "binding_sha256": _binding(agent, receipts, baseline_agent, baseline_receipts, otel),
        "current": {"agent": _blob(agent), "receipts": _blob(receipts)},
        "baseline": None if baseline_agent is None else {
            "agent": _blob(baseline_agent), "receipts": _blob(baseline_receipts)
        },
        "otel": None if otel is None else _blob(otel),
    }
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    if len(raw) > MAX_CASE_BYTES:
        raise InputError("case envelope exceeds 112 MiB limit")
    return raw


def _reject_constant(value):
    raise InputError("non-finite JSON values are invalid in a case")


def load(raw: bytes) -> dict:
    """Check fixity, re-audit all logs and rebuild enrichment without extracting files."""
    if not isinstance(raw, bytes) or len(raw) > MAX_CASE_BYTES:
        raise InputError("invalid or oversized case envelope")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise InputError("invalid case JSON") from exc
    _keys(obj, {"schema_version", "binding_sha256", "current", "baseline", "otel"}, "case envelope")
    if type(obj["schema_version"]) is not int or obj["schema_version"] != 1:
        raise InputError("unsupported case schema version")
    _keys(obj["current"], {"agent", "receipts"}, "current")
    a, r = (_decode(obj["current"][k]) for k in ("agent", "receipts"))
    ba = br = None
    if obj["baseline"] is not None:
        _keys(obj["baseline"], {"agent", "receipts"}, "baseline")
        ba, br = (_decode(obj["baseline"][k]) for k in ("agent", "receipts"))
    traces = None if obj["otel"] is None else _decode(obj["otel"])
    if obj["binding_sha256"] != _binding(a, r, ba, br, traces):
        raise InputError("case member binding mismatch")
    # Crucially, all members pass checks before the audit runs.
    return _pair(a, r, ba, br, traces)


def _save_bytes(output, content):
    fd, name = tempfile.mkstemp(dir=output.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.link(name, output)
    finally:
        os.unlink(name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    p = subs.add_parser("pack", help="private case containing full source logs")
    p.add_argument("--agent", type=Path, required=True)
    p.add_argument("--receipts", type=Path, required=True)
    p.add_argument("--baseline-agent", type=Path)
    p.add_argument("--baseline-receipts", type=Path)
    p.add_argument("--otel", type=Path)
    p.add_argument("--output", type=Path, required=True)
    op = subs.add_parser("open", help="verify and re-audit a case to new HTML")
    op.add_argument("case", type=Path)
    op.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "pack":
            if not args.output.name.lower().endswith(".rbcase.json"):
                raise InputError("--output must end in .rbcase.json")
            if (args.baseline_agent is None) != (args.baseline_receipts is None):
                raise InputError("baseline agent and receipts are a pair")
            if args.agent.samefile(args.receipts) or (
                args.baseline_agent is not None
                and args.baseline_agent.samefile(args.baseline_receipts)
            ):
                raise InputError("agent and receipt exports must be separate files")
            values = [_load(path) if path is not None else None for path in (
                args.agent, args.receipts, args.baseline_agent, args.baseline_receipts, args.otel
            )]
            _save_bytes(args.output, pack(*values))
            return 0
        if args.output.suffix.lower() not in {".html", ".htm"}:
            raise InputError("--output must end in .html or .htm")
        with args.case.open("rb") as handle:
            raw = handle.read(MAX_CASE_BYTES + 1)
        pair = load(raw)
        _publish(args.output, render(pair))
        return int(pair["current"]["report"]["has_findings"])
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"receiptboundary-case: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
