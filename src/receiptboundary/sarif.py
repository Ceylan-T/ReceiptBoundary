"""Export receipt audit findings as portable, non-security SARIF 2.1.0."""
import argparse
import json
from pathlib import Path
import sys
from urllib.parse import quote

from .audit import InputError
from .replay import _bundle
from .triage import GUIDANCE, triage


def _uri(path):
    if (not isinstance(path, str) or not path or path != path.strip()
            or any(part in {"", ".", ".."} for part in path.split("/"))
            or any(ch in path for ch in ("\\", ":", "#", "?"))
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)):
        raise InputError("artifact label must be a relative repository path")
    try:
        return quote(path, safe="/-._~")
    except UnicodeError as exc:
        raise InputError("invalid Unicode artifact label") from exc


def _location(ref, uris):
    return {
        "physicalLocation": {
            "artifactLocation": {"uri": uris[ref["source"]],
                                 "uriBaseId": "%SRCROOT%"},
            "region": {"startLine": ref["line"]},
        }
    }


def to_sarif(report, *, agent_uri="agent.jsonl", receipt_uri="receipts.jsonl"):
    """Serialize an actual audit report, not an externally supplied pass flag.

    Artifact labels indicate source locations within a logical repository
    root; they are never resolved against the local filesystem. Messages
    contain only static diagnosis guidance, not event IDs or digests.
    """
    uris = {"agent": _uri(agent_uri), "receipt": _uri(receipt_uri)}
    if uris["agent"] == uris["receipt"]:
        raise InputError("agent and receipt artifact labels must be distinct")
    findings = triage(report)["findings"]
    claims = {claim["evidence"]["seq"]: claim["evidence"]
              for output in report["outputs"] for claim in output["claims"]}
    rules = []
    for code, (severity, summary, suggestion) in sorted(GUIDANCE.items()):
        level = "error" if severity == "high" else "warning"
        rules.append({"id": code, "shortDescription": {"text": summary},
                      "help": {"text": suggestion},
                      "defaultConfiguration": {"level": level},
                      "properties": {"tags": ["reliability"],
                                     "problem.severity": level}})
    results = []
    for finding in findings:
        evidence = finding["evidence"]
        if not evidence:
            raise InputError("finding has no source evidence")
        primary = claims.get(finding["claim_seq"])
        if primary is None:
            primary = evidence[0]
        code = finding["code"]
        severity, summary, suggestion = GUIDANCE[code]
        result = {"ruleId": code, "level": "error" if severity == "high" else "warning",
                  "message": {"text": f"{summary} {suggestion}"},
                  "locations": [_location(primary, uris)]}
        related = [_location(ref, uris) for ref in evidence if ref != primary]
        if related:
            result["relatedLocations"] = [
                dict(location, id=i) for i, location in enumerate(related, 1)
            ]
        results.append(result)
    if len(results) > 25000:
        raise InputError("SARIF result limit exceeded (25000)")
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0", "runs": [{
                "tool": {"driver": {"name": "ReceiptBoundary", "rules": rules,
                                    "informationUri": "https://github.com/Ceylan-T/ReceiptBoundary"}},
                # Logical root; do not disclose the checkout's actual path.
                "originalUriBaseIds": {"%SRCROOT%": {
                    "uri": "file:///",
                    "description": {"text": "Logical repository root for caller-supplied artifact labels."}}},
                "results": results,
            }]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=Path, required=True)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--agent-uri", default="agent.jsonl", help="repository-relative display path")
    parser.add_argument("--receipt-uri", default="receipts.jsonl", help="repository-relative display path")
    parser.add_argument("--artifact-manifest", type=Path)
    parser.add_argument("--artifact-root", type=Path)
    args = parser.parse_args(argv)
    try:
        if bool(args.artifact_manifest) != bool(args.artifact_root):
            raise InputError("artifact manifest and root must be supplied together")
        lane = _bundle(args.agent, args.receipts, args.artifact_manifest, args.artifact_root)
        report = lane["report"]
        document = to_sarif(report, agent_uri=args.agent_uri, receipt_uri=args.receipt_uri)
    except (OSError, ValueError, RecursionError, RuntimeError) as exc:
        # Do not include potentially sensitive path or malformed event values.
        print(f"receiptboundary-sarif: could not generate SARIF ({type(exc).__name__}); "
              "check the export and artifact label arguments", file=sys.stderr)
        return 2
    print(json.dumps(document, ensure_ascii=True, indent=2))
    return int(report["has_findings"])


if __name__ == "__main__":
    sys.exit(main())
