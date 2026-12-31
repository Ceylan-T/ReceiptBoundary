"""Create a data-minimized Markdown incident summary from an audit.

This summary omits original values, but counts and event patterns may still be
sensitive. It is not anonymous evidence and cannot be re-audited.
"""
import argparse
from collections import Counter
from pathlib import Path
import sys

from .audit import OUTCOMES, InputError
from .replay import _bundle, _publish, demo_bundle

ARTIFACT_STATUSES = ("matching", "mismatched", "missing", "unmapped", "receipt_conflict")
REASONS = (
    ("multiple_effect_ids", "multiple effect IDs"),
    ("conflicts", "conflicting effect ID"),
    ("digest_mismatches", "digest mismatch"),
    ("pre_intent_receipts", "receipt before intent"),
    ("claim_digest_differs_from_intent", "claim changed payload"),
)


def _verdict(snapshot):
    if snapshot["supported"] is True:
        return "Supported"
    return " / ".join(label for field, label in REASONS if snapshot[field]) or "No matching effect"


def _status(snapshot):
    effects = snapshot["matching_effects"]
    return (
        f"{_verdict(snapshot)}; {len(effects)} matching effect IDs, "
        f"{sum(len(e['evidence']) for e in effects)} matching receipt deliveries"
    )


def _counts(values, allowed):
    counts = Counter(values)
    # Never emit an unknown key from the report.
    cells = [f"{name}: {counts[name]}" for name in sorted(allowed) if counts[name]]
    other = sum(n for k, n in counts.items() if k not in allowed)
    if other:
        cells.append(f"other: {other}")
    return ", ".join(cells) or "none"


def markdown(report: dict) -> str:
    """Project a trusted v1/v2 audit report onto fixed labels and numeric counts.

    Original IDs, digest strings, paths, source lines and event sequence numbers
    deliberately never enter the output. Output numbering is local to the
    summary, not an identifier or a mapping that can be used to re-import.
    """
    if report["schema_version"] not in (1, 2):
        raise InputError("unsupported audit report version")
    outputs = report["outputs"]
    lines = [
        "# ReceiptBoundary incident summary",
        "",
        "> Data-minimized summary of recorded evidence, not proof of execution.",
        "> Counts and event patterns may still identify incidents; review before sharing.",
        "> Not re-importable or suitable for independent evidence verification.",
        "",
        f"- Intended outputs: {len(outputs)}",
        f"- Overall audit findings: {'yes' if report['has_findings'] is True else 'no'}",
        f"- Unmatched receipt deliveries: {len(report['unmatched_receipts'])}",
    ]
    verification = report.get("artifact_verification")
    if verification is not None:
        lines.extend([
            "- Artifact verification at audit time: " + _counts(
                (f["status"] for f in verification["entries"]), ARTIFACT_STATUSES
            ),
        ])
    else:
        lines.append("- Artifact bytes not checked")
    for i, output in enumerate(outputs, 1):
        lines.extend([
            "", f"## Output {i:02d}", "",
            "- Tool outcomes: " + _counts(
                (x["outcome"] for x in output["tool_outcomes"]), OUTCOMES
            ),
            "- Final intent assessment: " + _status(output["by_end"]),
            f"- Claims: {len(output['claims'])}",
        ])
        for j, claim in enumerate(output["claims"], 1):
            lines.extend([
                f"  - Claim {j}: at claim — {_status(claim['at_claim'])}; "
                f"by end — {_status(claim['by_end'])}",
            ])
        if verification is not None:
            ident = output["identity"]
            entries = [f for f in verification["entries"] if all(
                ident[k] == f["identity"][k] for k in ("run_id", "operation_id", "output_id")
            )]
            lines.append("- Artifact status counts: " + _counts(
                (f["status"] for f in entries), ARTIFACT_STATUSES
            ))
    lines.extend(["", "Matching delivery counts do not include mismatched or conflicting effects.",
                  "A missing receipt never establishes that a retry is safe.", ""])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--agent", type=Path)
    parser.add_argument("--receipts", type=Path)
    parser.add_argument("--artifact-manifest", type=Path)
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.output.suffix.lower() != ".md":
            raise InputError("--output must end in .md")
        if args.demo:
            if any((args.agent, args.receipts, args.artifact_manifest, args.artifact_root)):
                raise InputError("--demo cannot be combined with external inputs")
            report = demo_bundle()["current"]["report"]
        else:
            if args.agent is None or args.receipts is None:
                raise InputError("provide --demo or both --agent and --receipts")
            if (args.artifact_manifest is None) != (args.artifact_root is None):
                raise InputError("--artifact-manifest and --artifact-root must be supplied together")
            if args.artifact_root is not None and args.artifact_root.resolve() in args.output.resolve().parents:
                raise InputError("save summary outside the artifact root")
            report = _bundle(args.agent, args.receipts, args.artifact_manifest, args.artifact_root)["report"]
        _publish(args.output, markdown(report))
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"receiptboundary-share: {exc}", file=sys.stderr)
        return 2
    return int(report["has_findings"])


if __name__ == "__main__":
    sys.exit(main())
