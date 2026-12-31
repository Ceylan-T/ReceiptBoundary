"""Validate an independently declared expected logical-output checklist.

The checklist states what ought to have been observed. It is not evidence that
an output exists, that a claim was accurate, or that execution was complete.
"""
from hashlib import sha256
import json
from pathlib import Path

from .audit import DIGEST, InputError, _unique, _no_constant


MAX_CONTRACT_BYTES = 1024 * 1024
MAX_EXPECTED = 4096
IDENTITY = ("run_id", "operation_id", "output_id")


def _identifier(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and not any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value))


def validate_contract(contract):
    """Return a fresh normalized v1 checklist with exact identifiers and order."""
    if not isinstance(contract, dict) or set(contract) != {
            "schema_version", "unexpected", "expected"}:
        raise InputError("unexpected or missing completion contract fields")
    if type(contract["schema_version"]) is not int or contract["schema_version"] != 1:
        raise InputError("completion contract schema_version must be 1")
    if contract["unexpected"] not in ("allow", "reject"):
        raise InputError("unexpected policy must be allow or reject")
    entries = contract["expected"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_EXPECTED:
        raise InputError("completion contract requires 1 to 4096 expected outputs")
    expected, seen = [], set()
    required = {*IDENTITY, "required_claim"}
    for entry in entries:
        if not isinstance(entry, dict) or not required <= set(entry) or (
                set(entry) - (required | {"digest"})):
            raise InputError("unexpected or missing expected-output fields")
        if not all(_identifier(entry[field]) for field in IDENTITY):
            raise InputError("expected-output identifiers must be nonempty exact strings")
        identity = tuple(entry[field] for field in IDENTITY)
        if identity in seen:
            raise InputError("duplicate expected-output identity")
        seen.add(identity)
        if type(entry["required_claim"]) is not bool:
            raise InputError("required_claim must be a JSON boolean")
        row = {field: entry[field] for field in IDENTITY}
        row["required_claim"] = entry["required_claim"]
        if "digest" in entry:
            digest = entry["digest"]
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                raise InputError("expected digest must be sha256: followed by 64 lowercase hex digits")
            row["digest"] = digest
        expected.append(row)
    return {"schema_version": 1, "unexpected": contract["unexpected"], "expected": expected}


def load_contract(path):
    """Read checklist once (maximum 1 MiB) and return normalized object + raw hash."""
    try:
        with Path(path).open("rb") as source:
            raw = source.read(MAX_CONTRACT_BYTES + 1)
        if len(raw) > MAX_CONTRACT_BYTES:
            raise InputError("completion contract exceeds 1 MiB")
        decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                             parse_constant=_no_constant)
        return validate_contract(decoded), sha256(raw).hexdigest()
    except InputError:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise InputError("unreadable or malformed completion contract") from exc


validate = validate_contract
