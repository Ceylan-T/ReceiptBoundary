"""Read bounded OTLP JSON traces as context, never as effect receipts."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

from .audit import InputError, _unique
from .trace_tree import trace_tree

MAX_BYTES = 16 * 1024 * 1024
MAX_SPANS = 4096
KEYS = ("run_id", "operation_id", "output_id", "attempt_id")
PREFIX = "receiptboundary."


def _arr(obj, key):
    if not isinstance(obj, dict) or not isinstance(obj.get(key, []), list):
        raise InputError("OTLP: expected array " + key)
    return obj.get(key, [])


def _attrs(obj):
    result = {}
    for item in _arr(obj, "attributes"):
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise InputError("OTLP: invalid attribute")
        key = item["key"]
        if key in result:
            raise InputError("OTLP: duplicate attribute key")
        val = item.get("value")
        result[key] = val.get("stringValue") if isinstance(val, dict) else None
    return result


def _id(raw, size, optional=False):
    if optional and raw in ("", None):
        return None
    if not isinstance(raw, str) or not re.fullmatch("[0-9a-fA-F]{" + str(size) + "}", raw):
        raise InputError("OTLP: invalid hexadecimal span/trace ID")
    if not int(raw, 16):
        raise InputError("OTLP: zero span/trace ID")
    return raw.lower()


def _timestamp(raw):
    if isinstance(raw, str) and re.fullmatch("[0-9]{1,20}", raw):
        raw = int(raw)
    if type(raw) is not int or not 0 <= raw < 2**64:
        raise InputError("OTLP: invalid uint64 nanosecond timestamp")
    return raw


def _const(value):
    raise InputError("OTLP: non-JSON constant")


def _loads(data):
    return json.loads(data, object_pairs_hook=_unique, parse_constant=_const)


def _documents(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise InputError("OTLP: trace exceeds 16 MiB limit")
    try:
        data = raw.decode("utf-8")
        if not data.strip():
            raise InputError("OTLP: empty export")
        try:
            yield _loads(data)
        except json.JSONDecodeError:
            # OTLP file exporter writes one export message per line.
            for line in data.split("\n"):
                if line.strip():
                    yield _loads(line)
    except (ValueError, RecursionError) as exc:
        raise InputError("OTLP: invalid UTF-8 or JSON document") from exc


def telemetry(raw, events):
    """Return sanitized spans and a context-only join to exact tool attempts."""
    attempts = defaultdict(list)
    for e in events:
        if e["kind"] == "tool_outcome":
            attempts[tuple(e[k] for k in KEYS)].append(e["seq"])
    seen = set()
    spans = []
    counts = Counter(total=0, matched=0, unmatched=0, ambiguous=0,
                     unmapped=0, clock_skew=0, errors=0)
    for doc in _documents(raw):
        if not isinstance(doc, dict) or "resourceSpans" not in doc:
            raise InputError("OTLP: expected resourceSpans export object")
        for resource in _arr(doc, "resourceSpans"):
            if not isinstance(resource, dict):
                raise InputError("OTLP: invalid resourceSpans entry")
            attrs = _attrs(resource.get("resource", {}))
            service = attrs.get("service.name")
            if not isinstance(service, str) or len(service) > 256:
                service = None
            for scope in _arr(resource, "scopeSpans"):
                for span in _arr(scope, "spans"):
                    if len(spans) == MAX_SPANS:
                        raise InputError("OTLP: span count exceeds 4096")
                    if not isinstance(span, dict):
                        raise InputError("OTLP: invalid span entry")
                    trace_id = _id(span.get("traceId"), 32)
                    span_id = _id(span.get("spanId"), 16)
                    parent = _id(span.get("parentSpanId"), 16, optional=True)
                    if parent == span_id or (trace_id, span_id) in seen:
                        raise InputError("OTLP: duplicate span identity or self-parent link")
                    seen.add((trace_id, span_id))
                    start = _timestamp(span.get("startTimeUnixNano"))
                    end = _timestamp(span.get("endTimeUnixNano"))
                    status_obj = span.get("status", {})
                    if not isinstance(status_obj, dict):
                        raise InputError("OTLP: invalid span status")
                    code = status_obj.get("code", 0)
                    if type(code) is not int or code not in (0, 1, 2):
                        raise InputError("OTLP: invalid numeric span status")
                    status = ("unset", "ok", "error")[code]
                    a = _attrs(span)
                    key = tuple(a.get(PREFIX + k) for k in KEYS)
                    candidates = attempts.get(key, []) if all(
                        isinstance(v, str) and v for v in key) else None
                    match = ("unmapped" if candidates is None else "unmatched"
                             if not candidates else "matched" if len(candidates) == 1
                             else "ambiguous")
                    spans.append(dict(trace_id=trace_id, span_id=span_id,
                                      parent_span_id=parent, start_ns=str(start),
                                      end_ns=str(end), duration_ns=str(end-start),
                                      status=status, service=service,
                                      match=match,
                                      matched_seq=candidates[0] if match == "matched" else None))
                    counts["total"] += 1
                    counts[match] += 1
                    counts["clock_skew"] += end < start
                    counts["errors"] += status == "error"
    return {"spans": spans, "summary": dict(counts), "tree": trace_tree(spans)}


def _read(path):
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise InputError("input exceeds 16 MiB limit")
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="OTLP JSON or JSONL")
    parser.add_argument("--agent", type=Path)
    parser.add_argument("--receipts", type=Path)
    args = parser.parse_args(argv)
    try:
        if (args.agent is None) != (args.receipts is None):
            raise InputError("provide both --agent and --receipts or neither")
        events = []
        if args.agent is not None:
            if args.agent.samefile(args.receipts):
                raise InputError("agent and receipt files must be separate")
            from .replay import build_bundle
            events = build_bundle(_read(args.agent), _read(args.receipts))["events"]
        data = telemetry(_read(args.input), events)
    except (ValueError, OSError, RecursionError) as exc:
        print("receiptboundary-otel: " + str(exc)[:512], file=sys.stderr)
        return 2
    print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
