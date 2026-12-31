"""Generate a standalone, offline HTML replay. No agent actions are executed."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib.resources import files
import io
import json
import os
from pathlib import Path
import sys
import tempfile

from .audit import InputError, _read, audit
from .artifacts import MAX_EXPORT_BYTES, _check_platform, _read_input, audit_artifacts


MAX_EVENTS = 4096
MAX_SAFE_INTEGER = 2**53 - 1
MAX_WORK = 200_000
MARKER = "__BUNDLE__"


def _timeline(agent, receipts):
    events = _read(agent, "agent") + _read(receipts, "receipt")
    if len(events) > MAX_EVENTS:
        raise InputError(f"replay supports at most {MAX_EVENTS} events per bundle")
    if any(e.seq > MAX_SAFE_INTEGER for e in events):
        raise InputError("seq exceeds JavaScript safe integer range")
    # Claim snapshots may expand quadratically. Bound repeated comparisons
    # before the auditor constructs nested evidence lists.
    claims = Counter(e.key for e in events if e.kind == "claim")
    deliveries = Counter(e.data["effect_id"] for e in events if e.kind == "effect")
    work = sum((1 + 2 * claims[e.key]) * deliveries[e.data["effect_id"]]
               for e in events if e.kind == "effect")
    if work > MAX_WORK:
        raise InputError("too many claim/receipt comparisons for interactive replay")
    return [e.data for e in sorted(events, key=lambda event: event.seq)]


def _load(path):
    with path.open("rb") as source:
        raw = source.read(MAX_EXPORT_BYTES + 1)
    if len(raw) > MAX_EXPORT_BYTES:
        raise InputError("export exceeds replay size limit")
    return raw


def build_bundle(agent: bytes, receipts: bytes) -> dict:
    """Validate two in-memory exports and return one replay lane."""
    if max(len(agent), len(receipts)) > MAX_EXPORT_BYTES:
        raise InputError("export exceeds replay size limit")
    return {"events": _timeline(agent, receipts), "report": audit(agent, receipts)}


def demo_bundle() -> dict:
    """Return the paired current/reference example, including audit reports."""
    demo = files("receiptboundary").joinpath("demo")

    def lane(prefix):
        return build_bundle(_load(demo.joinpath(prefix + "agent.jsonl")),
                            _load(demo.joinpath(prefix + "receipts.jsonl")))

    return enrich({"current": lane(""), "baseline": lane("baseline-")},
                  _load(demo.joinpath("traces.json")))


def _bundle(agent, receipts, manifest=None, root=None):
    if manifest is None:
        if agent.samefile(receipts):
            raise InputError("agent and receipt exports must be separate files")
        return build_bundle(_load(agent), _load(receipts))
    # Preserve the artifact auditor's stricter no-follow and alias checks.
    _check_platform()
    seen = set()
    a = _read_input(agent, MAX_EXPORT_BYTES, seen)
    r = _read_input(receipts, MAX_EXPORT_BYTES, seen)
    events = _timeline(a, r)
    report = audit_artifacts(agent, receipts, manifest, root)
    if report["input_sha256"] != {"agent": sha256(a).hexdigest(),
                                 "receipt": sha256(r).hexdigest()}:
        raise InputError("export changed during artifact audit")
    return {"events": events, "report": report}


def enrich(pair, traces=None):
    """Attach presentation-only context; never augment audit events with spans."""
    from .gate import compare_reports
    from .otel import telemetry
    from .share import markdown
    from .triage import triage

    current = pair["current"]
    baseline = pair.get("baseline")
    for lane in (current, baseline):
        if lane is not None:
            lane["triage"] = triage(lane["report"])
    current["incident_markdown"] = markdown(current["report"])
    if traces is not None:
        current["telemetry"] = telemetry(traces, current["events"])
    if baseline is not None:
        try:
            pair["gate"] = compare_reports(current["report"], baseline["report"])
        except InputError as exc:
            # Multi-run audits remain viewable; no implied green verdict.
            pair["gate"] = {"blocked": None, "unavailable": str(exc)}
    return pair


def render(bundle: dict) -> str:
    """Render an audited current lane and optional baseline into standalone HTML."""
    template = files("receiptboundary").joinpath("workbench.html").read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise InputError("invalid replay template")
    # Never let an identifier terminate an HTML script element or start a
    # comment. ASCII also escapes JS line separators and preserves Unicode.
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    data = io.StringIO()
    for part in encoder.iterencode(bundle):
        data.write(part.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026"))
        if data.tell() > 64 * 1024 * 1024:
            raise InputError("embedded replay JSON exceeds 64 MiB")
    return template.replace(MARKER, data.getvalue())


def _publish(output, html):
    # A same-directory hard link is atomic and refuses even dangling symlinks.
    # The temporary file starts private, since the HTML contains both logs.
    fd, name = tempfile.mkstemp(dir=output.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(html.encode("utf-8"))
        os.link(name, output)
    finally:
        os.unlink(name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--otel", type=Path, help="current OTLP JSON trace export (context only)")
    parser.add_argument("--demo", action="store_true", help="compare bundled example runs")
    parser.add_argument("--agent", type=Path, help="current agent JSONL")
    parser.add_argument("--receipts", type=Path, help="current receipt JSONL")
    parser.add_argument("--baseline-agent", type=Path, help="reference agent JSONL")
    parser.add_argument("--baseline-receipts", type=Path, help="reference receipt JSONL")
    parser.add_argument("--artifact-manifest", type=Path, help="current artifact manifest")
    parser.add_argument("--artifact-root", type=Path, help="current artifact directory")
    parser.add_argument("--output", required=True, type=Path, help="new HTML file, never overwritten")
    args = parser.parse_args(argv)
    try:
        if args.output.suffix.lower() not in {".html", ".htm"}:
            raise InputError("--output must end in .html or .htm")
        if args.demo:
            if any((args.otel, args.agent, args.receipts, args.baseline_agent, args.baseline_receipts,
                    args.artifact_manifest, args.artifact_root)):
                raise InputError("--demo cannot be combined with external inputs")
            pair = demo_bundle()
        else:
            if args.agent is None or args.receipts is None:
                raise InputError("provide --demo or both --agent and --receipts")
            if (args.baseline_agent is None) != (args.baseline_receipts is None):
                raise InputError("--baseline-agent and --baseline-receipts must be supplied together")
            if (args.artifact_manifest is None) != (args.artifact_root is None):
                raise InputError("--artifact-manifest and --artifact-root must be supplied together")
            if args.artifact_root is not None and args.artifact_root.resolve() in args.output.resolve().parents:
                raise InputError("save replay outside the artifact root")
            current = _bundle(args.agent, args.receipts, args.artifact_manifest, args.artifact_root)
            baseline = None
            if args.baseline_agent is not None:
                baseline = _bundle(args.baseline_agent, args.baseline_receipts)
            pair = enrich({"current": current, "baseline": baseline},
                          _load(args.otel) if args.otel else None)
        _publish(args.output, render(pair))
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"receiptboundary-replay: {exc}", file=sys.stderr)
        return 2
    findings = pair["current"]["report"]["has_findings"]
    print(f"{args.output}: {'findings' if findings else 'no findings'} in current bundle")
    return int(findings)


if __name__ == "__main__":
    sys.exit(main())
