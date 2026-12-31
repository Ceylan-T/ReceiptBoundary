"""Aggregate incident patterns across an explicitly ordered batch of runs."""
import argparse
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import sys

from .audit import InputError
from .gate import _findings, _index, _key
from .replay import _load, build_bundle

MAX_PAIRS = 64
MAX_RAW_BYTES = 64 * 1024 * 1024
MAX_CELLS = 100_000


def history(reports):
    """Aggregate validated v1 audit reports, each describing one execution.

    Run identifiers must be unique, except exact-repeat input exports. A
    repeated identifier with a changed export is deliberately ambiguous.
    Positions refer to accepted runs in caller-supplied order, not wall time.
    """
    runs, fingerprints, duplicates = [], set(), []
    seen = {}
    for supplied_position, report in enumerate(reports, 1):
        if supplied_position > MAX_PAIRS:
            raise InputError("history supports at most 64 supplied bundles")
        if report["schema_version"] != 1:
            raise InputError("history currently supports v1 evidence only")
        run_id, outputs = _index(report)
        digests = report["input_sha256"]
        pair = (digests["agent"], digests["receipt"])
        if run_id in seen:
            if seen[run_id] != pair:
                raise InputError("same run ID with different exports")
            duplicates.append({"run_id": run_id, "supplied_position": supplied_position})
            continue
        seen[run_id] = pair
        counts = {key: len(items) for key, items in _findings(report).items()}
        fingerprints.update(counts)
        if len(fingerprints) * (len(runs) + 1) > MAX_CELLS:
            raise InputError("history report exceeds the 100,000-cell limit")
        claims = {key: len(item["claims"]) for key, item in outputs.items()}
        orphans = {_key(item["identity"]) for item in report["unmatched_receipts"]}
        runs.append({
            "run_id": run_id, "position": len(runs) + 1, "counts": counts,
            "outputs": claims, "orphans": orphans,
        })
    if not runs:
        raise InputError("history requires at least one run")

    groups = []
    for fingerprint in sorted(fingerprints):
        operation, output, scope, code = fingerprint
        k = (operation, output)
        observations = []
        for run in runs:
            count = run["counts"].get(fingerprint, 0)
            if scope == "output":
                covered = k in run["outputs"] or (
                    code == "UNMATCHED_RECEIPT" and k in run["orphans"])
            else:
                covered = bool(run["outputs"].get(k, 0))
            # A recorded finding also establishes coverage for its own key.
            # Absent outputs or missing claims must not be counted as clean.
            observations.append(count if covered or count else None)
        affected_positions = [i for i, n in enumerate(observations, 1) if n]
        groups.append({
            "operation_id": operation, "output_id": output,
            "scope": scope, "code": code,
            "affected_runs": len(affected_positions),
            "eligible_runs": sum(n is not None for n in observations),
            "uncovered_runs": observations.count(None),
            "finding_instances": sum(n or 0 for n in observations),
            "first_observed_position": affected_positions[0],
            "last_observed_position": affected_positions[-1],
            "counts_by_run": observations,
        })
    groups.sort(key=lambda g: (-g["affected_runs"], -g["finding_instances"],
                              g["operation_id"], g["output_id"], g["scope"], g["code"]))
    return {
        "schema_version": 1,
        "runs": [{"run_id": r["run_id"], "position": r["position"],
                  "output_count": len(r["outputs"]), "claim_count": sum(r["outputs"].values()),
                  "finding_instances": sum(r["counts"].values())} for r in runs],
        "skipped_repeated_imports": duplicates,
        "groups": groups,
    }


def render_html(report):
    """Self-contained static report. All imported strings are escaped."""
    def cell(value, tag="td", cls=""):
        return f'<{tag} class="{cls}">{escape(str(value))}</{tag}>'

    headers = ["Operation", "Output", "Scope", "Finding", "Affected / eligible",
               "Instances", "First / last observation"]
    columns = "".join(cell(h, "th") for h in headers)
    columns += "".join(cell(f"#{r['position']}: {r['run_id']}", "th")
                       for r in report["runs"])
    rows = []
    for group in report["groups"]:
        row = "".join(cell(group[field]) for field in
                      ("operation_id", "output_id", "scope", "code"))
        row += cell(f"{group['affected_runs']} / {group['eligible_runs']}")
        row += cell(group["finding_instances"])
        row += cell(f"#{group['first_observed_position']} / #{group['last_observed_position']}")
        row += "".join(cell("—" if n is None else n, cls="absent" if n is None
                            else "affected" if n else "clear")
                       for n in group["counts_by_run"])
        rows.append("<tr>" + row + "</tr>")
    if not rows:
        rows.append(f'<tr><td colspan="{len(headers)+len(report["runs"])}">No findings observed in the supplied runs.</td></tr>')
    duplicates = len(report["skipped_repeated_imports"])
    return f"""<!DOCTYPE html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>ReceiptBoundary · Incident history</title>
<style>
body{{background:#f5f6f8;color:#182641;font:15px system-ui,sans-serif;margin:2rem}}
h1{{font-size:1.9rem}}p{{max-width:75ch}}table{{border-collapse:collapse;background:white}}
th,td{{padding:.65rem;border:1px solid #dce1ea;text-align:left;overflow-wrap:anywhere}}
th{{background:#14243e;color:white}}.affected{{background:#ffebe0;color:#982f13;font-weight:bold}}
.clear{{background:#dff4ee;color:#145f52}}.absent{{background:#edf0f7;color:#536581}}
.overflow{{overflow:auto;max-width:100%}}
</style>
<h1>Incident history</h1>
<p>{len(report["runs"])} unique runs; {duplicates} repeated imports skipped;
{len(report["groups"])} observed finding patterns.</p>
<p>Columns follow the supplied order, not wall time. Values are counts of findings
per scope (same fault can affect multiple scopes). Positive = observed findings,
0 = observed scope without that finding, — = no coverage. Missing coverage is
not proof of resolution. Rates are limited to these supplied runs.</p>
<div class="overflow"><table><thead><tr>{columns}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p>Contains original identifiers. Keep private. No causal or authenticity conclusions.</p>
</html>"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", nargs=2, metavar=("AGENT", "RECEIPTS"), type=Path,
                        action="append", required=True,
                        help="one execution's exports; repeat in observation order")
    parser.add_argument("--format", choices=("json", "html"), default="json")
    args = parser.parse_args(argv)
    try:
        if len(args.pair) > MAX_PAIRS:
            raise InputError("history supports at most 64 supplied bundles")

        def load():
            total = 0
            for agent, receipt in args.pair:
                if agent.samefile(receipt):
                    raise InputError("agent and receipt exports must be separate files")
                a, r = _load(agent), _load(receipt)
                total += len(a) + len(r)
                if total > MAX_RAW_BYTES:
                    raise InputError("history inputs exceed 64 MiB")
                yield build_bundle(a, r)["report"]

        report = history(load())
        print(render_html(report) if args.format == "html"
              else json.dumps(report, ensure_ascii=True, indent=2))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"receiptboundary-history: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
