"""Evaluate an explicit expected-output contract against separately captured evidence."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

from .audit import InputError
from .replay import _load

MAX_REPORT_BYTES = 64 * 1024 * 1024


def _serialize(obj):
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    buffer = io.StringIO()
    size = 0
    for fragment in encoder.iterencode(obj):
        size += len(fragment)
        if size > MAX_REPORT_BYTES:
            raise InputError("completion report exceeds 64 MiB")
        buffer.write(fragment)
    return buffer.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, type=Path)
    parser.add_argument("--receipts", required=True, type=Path)
    parser.add_argument("--contract", required=True, type=Path)
    parser.add_argument("--format", choices=("json", "html"), default="json")
    args = parser.parse_args(argv)
    from .completion_contract import load_contract
    from .completion import assess_exports
    try:
        if args.agent.samefile(args.receipts):
            raise InputError("agent and receipt exports must be separate files")
        agent, receipts = _load(args.agent), _load(args.receipts)
        contract, contract_hash = load_contract(args.contract)
        report = assess_exports(agent, receipts, contract)
        report["input_sha256"] = {"agent": sha256(agent).hexdigest(),
                                  "receipt": sha256(receipts).hexdigest()}
        report["contract_sha256"] = contract_hash
        raw = _serialize(report)
        if args.format == "html":
            from .completion_report import render_html
            raw = render_html(report)
            if len(raw.encode("utf-8")) > MAX_REPORT_BYTES:
                raise InputError("completion HTML report exceeds 64 MiB")
    except (OSError, ValueError, RecursionError, TypeError, OverflowError) as exc:
        print(f"receiptboundary-completion: {exc}", file=sys.stderr)
        return 2
    print(raw)
    return int(not report["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
