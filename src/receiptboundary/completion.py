"""Evaluate supplied evidence against explicit expected output identities.

This is a completeness check relative to the supplied contract, not proof
that physical actions took place or that evidence is authentic.
"""
from collections import Counter, defaultdict
from hashlib import sha256

from .audit import InputError, _identity, _read, audit
from .artifacts import MAX_EXPORT_BYTES
from .completion_contract import validate_contract
from .replay import _timeline

FIELDS = ("run_id", "operation_id", "output_id")
MAX_REFS = 32


def _key(identity):
    return tuple(identity[name] for name in FIELDS)


def _snapshot_refs(snapshot):
    return [
        *(ref for effect in snapshot["matching_effects"] for ref in effect["evidence"]),
        *snapshot["digest_mismatches"], *snapshot["pre_intent_receipts"],
        *(ref for conflict in snapshot["conflicts"] for ref in conflict["evidence"]),
    ]


def assess(report, contract):
    """Assess a validated v1/v2 audit report (including an explicit empty export).

    Missing intent remains distinct from orphan receipts. Optional claim means
    no claim is required, not that a recorded claim may be unsupported.
    Unexpected identities are shown under either policy.
    """
    contract = validate_contract(contract)
    if report["schema_version"] not in (1, 2):
        raise InputError("expected a v1 or v2 audit report")
    outputs = {_key(output["identity"]): output for output in report["outputs"]}
    orphans = defaultdict(list)
    for receipt in report["unmatched_receipts"]:
        orphans[_key(receipt["identity"])].append(receipt["evidence"])
    artifacts = defaultdict(list)
    for artifact in report.get("artifact_verification", {}).get("entries", []):
        artifacts[_key(artifact["identity"])].append(artifact)
    expected = {_key(item): item for item in contract["expected"]}
    entries = []
    all_keys = list(expected) + sorted((outputs.keys() | orphans.keys()) - expected.keys())
    for key in all_keys:
        item = expected.get(key)
        observed = outputs.get(key)
        claims = observed["claims"] if observed else []
        intent_digest = observed["intent"]["digest"] if observed else None
        expected_digest = item.get("digest") if item else None
        required = item["required_claim"] if item else None
        codes, refs = [], []

        if item is None:
            codes.append("UNEXPECTED_IDENTITY")
        if observed is None:
            if item is not None:
                codes.append("MISSING_INTENT")
        else:
            refs.append(observed["intent"]["evidence"])
            if expected_digest is not None and expected_digest != intent_digest:
                codes.append("DIGEST_MISMATCH")
            final = observed["by_end"]
            if not final["supported"]:
                codes.append("END_UNSUPPORTED")
            refs.extend(_snapshot_refs(final))
        if orphans.get(key):
            codes.append("ORPHAN_RECEIPT")
            refs.extend(orphans[key])
        if required and not claims:
            codes.append("REQUIRED_CLAIM_MISSING")
        if any(not claim["at_claim"]["supported"] and claim["by_end"]["supported"]
               for claim in claims):
            codes.append("LATE_EVIDENCE")
        if any(not claim["by_end"]["supported"] for claim in claims):
            codes.append("CLAIM_UNSUPPORTED")
        for claim in claims:
            refs.append(claim["evidence"])
            refs.extend(_snapshot_refs(claim["at_claim"]))
            refs.extend(_snapshot_refs(claim["by_end"]))
        if any(artifact["status"] != "matching" for artifact in artifacts[key]):
            codes.append("ARTIFACT_UNVERIFIED")
        for artifact in artifacts[key]:
            refs.extend(artifact["receipt_evidence"])
        unique_refs = sorted({(ref["seq"], ref["source"], ref["line"]) for ref in refs})
        status = ("unexpected_allowed" if item is None and contract["unexpected"] == "allow"
                  else "not_met" if codes else "met")
        entries.append({
            "identity": dict(zip(FIELDS, key)), "expected": item is not None,
            "required_claim": required, "expected_digest": expected_digest,
            "intent_digest": intent_digest, "claim_count": len(claims),
            "status": status, "codes": codes,
            "evidence": [{"source": source, "line": line, "seq": seq}
                         for seq, source, line in unique_refs[:MAX_REFS]],
            "evidence_omitted": max(0, len(unique_refs) - MAX_REFS),
        })
    counts = Counter(entry["status"] for entry in entries)
    return {"schema_version": 1, "kind": "completion", "complete": counts["not_met"] == 0,
            "entries": entries,
            "counts": {state: counts[state] for state in ("met", "not_met", "unexpected_allowed")}}


def assess_exports(agent_bytes, receipt_bytes, contract):
    """Validate two raw exports, including the case where no intents were emitted.

    Existing audit always requires at least one intent and still rejects any
    agent event without a preceding intent. Completion alone also accepts a
    legitimately empty agent stream (possibly with orphan receipts); it then
    has no evidence of the expected intents, which fails the contract.
    """
    if max(len(agent_bytes), len(receipt_bytes)) > MAX_EXPORT_BYTES:
        raise InputError("export exceeds replay size limit")
    events = _timeline(agent_bytes, receipt_bytes)
    if any(event["kind"] != "effect" for event in events):
        report = audit(agent_bytes, receipt_bytes)
    else:
        # _timeline already validated both streams and all event/order bounds.
        # There are no agent events, so receipt-local uniqueness also implies
        # global sequence uniqueness.
        receipts = _read(receipt_bytes, "receipt")
        report = {
            "schema_version": 1,
            "input_sha256": {"agent": sha256(agent_bytes).hexdigest(),
                             "receipt": sha256(receipt_bytes).hexdigest()},
            "end_seq": receipts[-1].seq if receipts else 0,
            "outputs": [],
            "unmatched_receipts": [
                {"identity": _identity(event.key), "effect_id": event.data["effect_id"],
                 "evidence": event.ref} for event in receipts],
            "has_findings": bool(receipts),
        }
    result = assess(report, contract)
    result["input_sha256"] = report["input_sha256"]
    return result
