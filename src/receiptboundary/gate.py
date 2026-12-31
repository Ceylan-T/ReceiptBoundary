"""Compare one audited run against a baseline without masking new faults."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

from .audit import InputError
from .triage import triage
from .replay import _load, build_bundle


def _key(identity):
    return identity["operation_id"], identity["output_id"]


def _index(report):
    outputs = report["outputs"]
    runs = {item["identity"]["run_id"] for item in
            outputs + report["unmatched_receipts"]}
    if len(runs) != 1:
        raise InputError("gate requires exactly one run in each bundle")
    by_key = {_key(item["identity"]): item for item in outputs}
    if len(by_key) != len(outputs):
        raise InputError("ambiguous operation/output identity")
    return runs.pop(), by_key


def _findings(report):
    grouped = defaultdict(list)
    # An unmatched effect is a finding, but redelivery of the same logical
    # effect must not increase gate debt. Retain all delivery refs in the group.
    unmatched = defaultdict(list)
    for receipt in report["unmatched_receipts"]:
        unmatched[(*_key(receipt["identity"]), receipt["effect_id"])].append(receipt)
    for finding in triage(report)["findings"]:
        if finding["code"] == "UNMATCHED_RECEIPT":
            continue
        scope = "claim" if finding["claim_seq"] is not None else "output"
        ident = _key(finding["identity"])
        grouped[(*ident, scope, finding["code"])].append(finding)
    for (*ident, effect_id), receipts in unmatched.items():
        grouped[(*ident, "output", "UNMATCHED_RECEIPT")].append({
            "effect_id": effect_id,
            "evidence": [r["evidence"] for r in receipts],
        })
    # Count unsupported snapshots separately: same claim reason may move
    # from claim-time to end without changing the diagnostic code.
    for output in report["outputs"]:
        for claim in output["claims"]:
            for phase in ("at_claim", "by_end"):
                if not claim[phase]["supported"]:
                    grouped[(*_key(output["identity"]), phase,
                             "UNSUPPORTED_SNAPSHOT")].append(
                        {"claim_seq": claim["evidence"]["seq"],
                         "evidence": [claim["evidence"]]})
    return grouped


def compare_reports(current_report, baseline_report):
    """Compare trusted reports from the auditor (schema v1 only).

    Count instances by output, phase and diagnostic code. This is an aggregate
    comparison, not a matching of individual claim/attempt/effect identities.
    Tool outcomes alone are not proof of effects and are not gate conditions.
    """
    if any(r["schema_version"] != 1 for r in
           (current_report, baseline_report)):
        raise InputError("gate currently compares schema v1 evidence reports only")
    current_run, current = _index(current_report)
    baseline_run, baseline = _index(baseline_report)
    old, new = _findings(baseline_report), _findings(current_report)
    regressions, persistent, resolved = [], [], []
    for key in sorted(old.keys() | new.keys()):
        before, after = len(old.get(key, [])), len(new.get(key, []))
        operation_id, output_id, scope, code = key
        item = {"operation_id": operation_id, "output_id": output_id,
                "scope": scope, "code": code, "baseline_count": before,
                "current_count": after,
                "baseline_findings": old.get(key, []),
                "current_findings": new.get(key, [])}
        if after > before:
            regressions.append(item)
        elif after < before:
            resolved.append(item)
        else:
            persistent.append(item)
    coverage_losses = []
    for key, item in sorted(baseline.items()):
        new_item = current.get(key)
        before = len(item["claims"])
        after = len(new_item["claims"]) if new_item is not None else 0
        if new_item is None or after < before:
            coverage_losses.append({
                "operation_id": key[0], "output_id": key[1],
                "code": "OUTPUT_REMOVED" if new_item is None else "CLAIM_COUNT_DECREASED",
                "baseline_claims": before, "current_claims": after,
                "baseline_intent": item["intent"]["evidence"],
            })
    return {"schema_version": 1, "baseline_run": baseline_run,
            "current_run": current_run,
            "input_sha256": {"baseline": baseline_report["input_sha256"],
                             "current": current_report["input_sha256"]},
            "blocked": bool(regressions or coverage_losses),
            "regressions": regressions, "persistent": persistent,
            "resolved": resolved, "coverage_losses": coverage_losses}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("agent", "receipts", "baseline-agent", "baseline-receipts"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        reports = []
        for agent, receipt in ((args.agent, args.receipts),
                               (args.baseline_agent, args.baseline_receipts)):
            if agent.samefile(receipt):
                raise InputError("agent and receipt exports must be separate files")
            reports.append(build_bundle(_load(agent), _load(receipt))["report"])
        report = compare_reports(*reports)
    except (OSError, InputError, ValueError, RecursionError) as error:
        print(f"receiptboundary-gate: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print("ReceiptBoundary gate: " + ("BLOCKED" if report["blocked"] else "PASS"))
        for group in ("regressions", "coverage_losses", "persistent", "resolved"):
            print(f"{group}: {len(report[group])}")
            for entry in report[group]:
                identity = json.dumps([entry["operation_id"], entry["output_id"]])
                print(f"  {identity} {entry.get('scope', 'coverage')} {entry['code']}: "
                      f"{entry.get('baseline_count', entry.get('baseline_claims'))} -> "
                      f"{entry.get('current_count', entry.get('current_claims'))}")
    return int(report["blocked"])


if __name__ == "__main__":
    sys.exit(main())
