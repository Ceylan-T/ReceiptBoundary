"""Evidence-backed triage; derived from a validated v1 or v2 audit report."""

# Descriptions deliberately state observations, not causal explanations.
GUIDANCE = {
    "MULTIPLE_EFFECT_IDS": ("high", "More than one effect ID was recorded for a once-only output.",
                            "Inspect the destination for separate copies and check the operation's idempotency key before any retry."),
    "EFFECT_ID_CONFLICT": ("high", "An effect ID has conflicting identities or digests.",
                           "Inspect the receipt producer's ID scope and version history."),
    "DIGEST_MISMATCH": ("high", "A recorded digest differs from the expected digest.",
                        "Compare immutable payload versions with the original digest."),
    "CLAIM_DRIFT": ("high", "The claim's digest differs from the intent's digest.",
                    "Check which version the agent claimed and whether a new intent was required."),
    "ARTIFACT_MISSING": ("high", "The mapped artifact was missing at audit time.",
                         "Check the mapping and destination. Missing now does not prove it never existed."),
    "ARTIFACT_UNMAPPED": ("medium", "The receipt had no artifact manifest mapping.",
                          "Supply a mapping from an independently exported artifact inventory."),
    "ARTIFACT_MISMATCHED": ("high", "The observed artifact bytes differ from the recorded digest.",
                            "Check for a different payload version or subsequent file changes."),
    "ARTIFACT_RECEIPT_CONFLICT": ("high", "Artifact verification encountered conflicting receipts.",
                                  "Resolve the receipt identity conflict before interpreting the bytes."),
    "LATE_EVIDENCE": ("medium", "A claim was unsupported when made but supported at bundle end.",
                      "Inspect the receipt arrival boundary and when the agent issued the claim."),
    "SUPPORT_LOST": ("high", "A claim was supported when made but unsupported at bundle end.",
                     "Inspect subsequent records for changes in the evidence."),
    "NO_RECEIPT": ("high", "No corresponding receipt appears in the bundle.",
                   "Check the independent receipt export and destination. Missing evidence alone does not authorize a retry."),
    "UNMATCHED_RECEIPT": ("medium", "A receipt has no corresponding intent in the bundle.",
                          "Check the run, operation and output identifiers and export completeness."),
    "PRE_INTENT": ("high", "A corresponding receipt predates the recorded intent.",
                   "Check collector order and whether the receipt belongs to another operation."),
    "UNSUPPORTED_OUTPUT": ("high", "The final output assessment is unsupported.",
                           "Review the intent and all recorded effects before acting."),
    "UNSUPPORTED_CLAIM": ("high", "The claim lacks sufficient supporting evidence.",
                          "Review both claim-time and final evidence before acting."),
}


def _refs(snapshot):
    return [
        *(ref for match in snapshot["matching_effects"] for ref in match["evidence"]),
        *snapshot["digest_mismatches"], *snapshot["pre_intent_receipts"],
        *(ref for conflict in snapshot["conflicts"] for ref in conflict["evidence"]),
    ]


def _issues(snapshot):
    codes = {}
    if snapshot["supported"]:
        return codes
    if snapshot["multiple_effect_ids"]:
        codes["MULTIPLE_EFFECT_IDS"] = _refs(snapshot)
    if snapshot["conflicts"]:
        codes["EFFECT_ID_CONFLICT"] = [ref for c in snapshot["conflicts"] for ref in c["evidence"]]
    if snapshot["digest_mismatches"]:
        codes["DIGEST_MISMATCH"] = snapshot["digest_mismatches"]
    if snapshot["claim_digest_differs_from_intent"]:
        codes["CLAIM_DRIFT"] = []
    if snapshot["pre_intent_receipts"]:
        codes["PRE_INTENT"] = snapshot["pre_intent_receipts"]
    return codes


def triage(report):
    """Return versioned findings; never modifies the underlying audit report.

    Evidence lists contain bounded, distinct references ordered by collector
    sequence; claim and intent references are retained alongside receipt refs.
    Observations describe supplied records, not the truth of external effects.
    """
    if report["schema_version"] not in (1, 2):
        raise ValueError("unsupported audit report schema")
    findings = []

    def emit(code, identity, claim, refs):
        severity, summary, next_check = GUIDANCE[code]
        refs = sorted({(r["seq"], r["source"], r["line"]) for r in refs})
        findings.append({
            "code": code, "severity": severity, "identity": dict(identity),
            "claim_seq": claim, "evidence": [
                {"source": source, "line": line, "seq": seq}
                for seq, source, line in refs[:32]
            ], "evidence_omitted": max(0, len(refs) - 32),
            "summary": summary, "next_check": next_check,
        })

    for output in report["outputs"]:
        identity = output["identity"]
        intent = output["intent"]["evidence"]
        final = output["by_end"]
        if not final["supported"]:
            issues = _issues(final)
            if not _refs(final):
                issues["NO_RECEIPT"] = []
            if not issues:
                issues["UNSUPPORTED_OUTPUT"] = _refs(final)
            for code, evidence in issues.items():
                emit(code, identity, None, [intent, *evidence])
        for claim in output["claims"]:
            start, end = claim["at_claim"], claim["by_end"]
            if start["supported"] and end["supported"]:
                continue
            codes = {code: list(refs) for code, refs in _issues(start).items()}
            for code, refs in _issues(end).items():
                codes.setdefault(code, []).extend(refs)
            if not start["supported"] and end["supported"]:
                codes["LATE_EVIDENCE"] = _refs(end)
            if start["supported"] and not end["supported"]:
                codes["SUPPORT_LOST"] = _refs(start) + _refs(end)
            if not end["supported"] and not _refs(end):
                codes["NO_RECEIPT"] = []
            if not codes:
                codes["UNSUPPORTED_CLAIM"] = _refs(start) + _refs(end)
            for code, evidence in codes.items():
                emit(code, identity, claim["evidence"]["seq"],
                     [intent, claim["evidence"], *evidence])

    for receipt in report["unmatched_receipts"]:
        emit("UNMATCHED_RECEIPT", receipt["identity"], None, [receipt["evidence"]])
    for item in report.get("artifact_verification", {}).get("entries", []):
        if item["status"] != "matching":
            identity = {name: item["identity"][name]
                        for name in ("run_id", "operation_id", "output_id")}
            emit("ARTIFACT_" + item["status"].upper(), identity, None,
                 item["receipt_evidence"])

    findings.sort(key=lambda f: (f["severity"] != "high", f["evidence"][0]["seq"],
                                 f["code"], f["claim_seq"] or 0))
    return {"version": 1, "findings": findings,
            "counts": {level: sum(f["severity"] == level for f in findings)
                       for level in ("high", "medium")}}
