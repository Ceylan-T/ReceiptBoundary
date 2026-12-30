"""Strict, deterministic reconciliation of two separately supplied JSONL exports."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any


class InputError(ValueError):
    """Malformed or ambiguous input; no partial audit is returned."""


COMMON = {"seq", "kind", "run_id", "operation_id", "output_id"}
FIELDS = {
    "intent": {"digest"},
    "claim": {"digest"},
    "tool_outcome": {"attempt_id", "outcome"},
    "effect": {"digest", "effect_id"},
}
OUTCOMES = {"transport_ack", "api_completed", "tool_result", "tool_error",
            "timeout", "unavailable", "action_succeeded", "action_failed"}
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _no_constant(value):
    raise InputError(f"non-JSON constant {value!r}")


@dataclass(frozen=True)
class Event:
    data: dict[str, Any]
    source: str
    line: int

    @property
    def seq(self):
        return self.data["seq"]

    @property
    def kind(self):
        return self.data["kind"]

    @property
    def key(self):
        return tuple(self.data[k] for k in ("run_id", "operation_id", "output_id"))

    @property
    def ref(self):
        return {"source": self.source, "line": self.line, "seq": self.seq}


def _read(raw: bytes, source: str) -> list[Event]:
    try:
        contents = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{source}: invalid UTF-8") from exc
    events = []
    prev = 0
    for line, text in enumerate(contents.split("\n"), 1):
        if not text.strip():
            continue
        try:
            row = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
            if not isinstance(row, dict):
                raise InputError("expected object")
            kind = row.get("kind")
            permitted = {"intent", "claim", "tool_outcome"} if source == "agent" else {"effect"}
            if not isinstance(kind, str) or kind not in permitted:
                raise InputError(f"event kind not permitted in {source} export")
            required = COMMON | FIELDS[kind]
            if set(row) != required:
                raise InputError(f"missing fields {sorted(required-set(row))}; unexpected fields {sorted(set(row)-required)}")
            seq = row["seq"]
            if type(seq) is not int or seq <= prev:
                raise InputError("seq must be a positive, strictly increasing integer per export")
            prev = seq
            for field in required - {"seq", "kind", "digest", "outcome"}:
                value = row[field]
                if not isinstance(value, str) or not value or value != value.strip() or any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value):
                    raise InputError(f"{field} must be a nonempty, unpadded identifier")
            if "digest" in row and (not isinstance(row["digest"], str) or not DIGEST.fullmatch(row["digest"])):
                raise InputError("digest must be sha256: followed by 64 lowercase hex digits")
            if "outcome" in row and (not isinstance(row["outcome"], str) or row["outcome"] not in OUTCOMES):
                raise InputError("unknown tool outcome")
            events.append(Event(row, source, line))
        except (ValueError, RecursionError) as exc:
            raise InputError(f"{source}:{line}: {exc}") from exc
    return events


def _identity(key):
    return dict(zip(("run_id", "operation_id", "output_id"), key))


def _snapshot(intent, receipts, identity_index, boundary, expected_digest):
    # Only evidence at or before the given collector boundary is considered.
    eligible = [r for r in receipts if r.seq <= boundary]
    matching = defaultdict(list)
    wrong, pre_intent, conflicts = [], [], []
    for r in eligible:
        if r.seq < intent.seq:
            pre_intent.append(r.ref)
            continue
        effect_id = r.data["effect_id"]
        variants = {(x.key, x.data["digest"]) for x in identity_index[effect_id] if x.seq <= boundary}
        if len(variants) > 1:
            conflicts.append({"effect_id": effect_id, "evidence": [x.ref for x in identity_index[effect_id] if x.seq <= boundary]})
        if r.data["digest"] != expected_digest:
            wrong.append(r.ref)
        elif len(variants) == 1:
            matching[effect_id].append(r.ref)
    count = len(matching)
    # Distinct IDs, including incorrect payloads, indicate separate reported effects.
    duplicate = len({r.data["effect_id"] for r in eligible if r.seq >= intent.seq}) > 1
    digest_drift = expected_digest != intent.data["digest"]
    supported = count == 1 and not (wrong or pre_intent or conflicts or duplicate or digest_drift)
    return {
        "supported": supported,
        "matching_effects": [{"effect_id": eid, "evidence": refs} for eid, refs in sorted(matching.items())],
        "digest_mismatches": wrong,
        "pre_intent_receipts": pre_intent,
        "conflicts": list({c["effect_id"]: c for c in conflicts}.values()),
        "multiple_effect_ids": duplicate,
        "claim_digest_differs_from_intent": digest_drift,
    }


def audit(agent_export: bytes, receipt_export: bytes) -> dict:
    """Audit two UTF-8 JSONL byte streams. No network, file mutation or action execution."""
    agent = _read(agent_export, "agent")
    provider = _read(receipt_export, "receipt")
    events = sorted(agent + provider, key=lambda e: e.seq)
    if len({e.seq for e in events}) != len(events):
        raise InputError("collector seq must be globally unique across exports")
    intents = {}
    claims, outcomes, receipts, identities = (defaultdict(list) for _ in range(4))
    orphans = []
    for event in events:
        key = event.key
        if event.kind == "intent":
            if key in intents:
                raise InputError(f"{event.source}:{event.line}: duplicate intent identity")
            intents[key] = event
        elif event.kind == "effect":
            receipts[key].append(event)
            identities[event.data["effect_id"]].append(event)
        elif key not in intents:
            raise InputError(f"{event.source}:{event.line}: {event.kind} has no preceding intent")
        elif event.kind == "claim":
            claims[key].append(event)
        else:
            outcomes[key].append(event)
    if not intents:
        raise InputError("agent export must contain at least one intent")
    for key, group in receipts.items():
        if key not in intents:
            orphans.extend({"identity": _identity(key), "effect_id": r.data["effect_id"], "evidence": r.ref} for r in group)
    last = events[-1].seq if events else 0
    outputs = []
    has_findings = bool(orphans)
    for key, intent in sorted(intents.items(), key=lambda p: p[1].seq):
        snapshot = lambda boundary, digest: _snapshot(intent, receipts[key], identities, boundary, digest)
        final = snapshot(last, intent.data["digest"])
        checked = []
        for claim in claims[key]:
            at = snapshot(claim.seq, claim.data["digest"])
            end = snapshot(last, claim.data["digest"])
            checked.append({"evidence": claim.ref, "digest": claim.data["digest"], "at_claim": at, "by_end": end})
            has_findings |= not at["supported"] or not end["supported"]
        has_findings |= not final["supported"]
        outputs.append({
            "identity": _identity(key),
            "intent": {"digest": intent.data["digest"], "evidence": intent.ref},
            "tool_outcomes": [{"attempt_id": o.data["attempt_id"], "outcome": o.data["outcome"], "evidence": o.ref} for o in outcomes[key]],
            "claims": checked,
            "by_end": final,
        })
    return {
        "schema_version": 1,
        "input_sha256": {"agent": sha256(agent_export).hexdigest(), "receipt": sha256(receipt_export).hexdigest()},
        "end_seq": last,
        "outputs": outputs,
        "unmatched_receipts": orphans,
        "has_findings": bool(has_findings),
    }
