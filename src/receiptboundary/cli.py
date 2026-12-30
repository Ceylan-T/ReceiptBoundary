"""Command-line interface; writes reports to stdout only."""
import argparse
import json
from pathlib import Path
import sys

from .audit import audit, InputError
from .artifacts import audit_artifacts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, type=Path, help="agent intent, claim and tool-outcome JSONL")
    parser.add_argument("--receipts", required=True, type=Path, help="separate provider effect receipt JSONL")
    parser.add_argument("--format", choices=("json", "text"), default="text")
    parser.add_argument("--artifact-manifest", type=Path, help="strict JSON manifest of recorded receipts and relative payload paths")
    parser.add_argument("--artifact-root", type=Path, help="dedicated local directory containing explicitly mapped payloads")
    args = parser.parse_args(argv)
    try:
        if (args.artifact_manifest is None) != (args.artifact_root is None):
            raise InputError("--artifact-manifest and --artifact-root must be supplied together")
        if args.artifact_manifest is not None:
            report = audit_artifacts(args.agent, args.receipts, args.artifact_manifest, args.artifact_root)
        else:
            if args.agent.samefile(args.receipts):
                raise InputError("agent and receipt exports must be separate files")
            report = audit(args.agent.read_bytes(), args.receipts.read_bytes())
    except (InputError, OSError) as exc:
        print(f"receiptboundary: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print(f"ReceiptBoundary v{report['schema_version']} | outputs={len(report['outputs'])} | unmatched receipts={len(report['unmatched_receipts'])}")
        for output in report["outputs"]:
            print(" / ".join(json.dumps(v, ensure_ascii=True) for v in output["identity"].values()))
            for event in output["tool_outcomes"]:
                print(f"  tool {event['evidence']['seq']}: {event['outcome']}")
            for claim in output["claims"]:
                print(f"  claim {claim['evidence']['seq']}: at claim={_label(claim['at_claim'])}; by end={_label(claim['by_end'])}")
            print(f"  intent by end={_label(output['by_end'])}")
        if report["schema_version"] == 2:
            verification = report["artifact_verification"]
            print("ARTIFACT VERIFICATION (audit-time local bytes only)")
            for artifact in verification["entries"]:
                identity = " / ".join(json.dumps(v, ensure_ascii=True) for v in artifact["identity"].values())
                path = json.dumps(artifact["path"], ensure_ascii=True)
                print(f"  {identity}: {artifact['status']}; path={path}")
            print("FINDINGS" if report["has_findings"] else "NO FINDINGS")
        else:
            print("FINDINGS" if report["has_findings"] else "NO RECONCILIATION FINDINGS")
    return 1 if report["has_findings"] else 0


def _label(snapshot):
    if snapshot["supported"]:
        return "supported"
    reasons = [k for k in ("digest_mismatches", "pre_intent_receipts", "conflicts", "multiple_effect_ids", "claim_digest_differs_from_intent") if snapshot[k]]
    if not snapshot["matching_effects"]:
        reasons.append("no matching effect")
    return "not confirmed (" + ", ".join(reasons) + ")"


if __name__ == "__main__":
    sys.exit(main())
