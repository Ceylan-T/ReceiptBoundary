"""Strict independent checklist validation tests, synthetic inputs only."""
import copy
from hashlib import sha256
import io
import json
import unittest
from unittest.mock import patch

from receiptboundary.audit import InputError
from receiptboundary.completion_contract import load_contract, validate_contract


def fixture():
    return {"schema_version": 1, "unexpected": "reject", "expected": [
        {"run_id":"run", "operation_id":"export", "output_id":"007",
         "required_claim":True, "digest":"sha256:"+"a"*64},
        {"run_id":"run", "operation_id":"export", "output_id":"7",
         "required_claim":False},
    ]}


class CompletionContractTests(unittest.TestCase):
    def test_exact_identities_order_and_copy(self):
        raw = fixture()
        actual = validate_contract(raw)
        self.assertEqual(actual,raw)
        self.assertNotIn("digest",actual["expected"][1])
        self.assertEqual([x["output_id"] for x in actual["expected"]],["007","7"])
        actual["expected"][0]["output_id"] = "mutated"
        self.assertEqual(raw["expected"][0]["output_id"],"007")
        self.assertEqual(validate_contract(dict(raw,unexpected="allow"))["unexpected"],"allow")

    def test_invalid_top_fields(self):
        for update in ({"schema_version":True},{"schema_version":2},{"extra":1},
                       {"unexpected":"skip"},{"unexpected":[]},{"expected":[]},
                       {"expected":"text"},{"expected":[fixture()["expected"][0]]*4097}):
            with self.subTest(update=str(update)[:80]), self.assertRaises(InputError):
                validate_contract(dict(fixture(),**update))

    def test_exact_identifiers_and_booleans(self):
        for update in ({"run_id":""},{"run_id":" padded"},{"operation_id":"line\nbreak"},
                       {"output_id":"\ud800"},{"output_id":7},{"required_claim":1},
                       {"required_claim":"true"},{"digest":None},{"digest":"sha256:"+"A"*64},
                       {"digest":"sha256:"+"a"*63},{"digest":"a"*64},{"extra":True}):
            obj = fixture()
            obj["expected"][0].update(update)
            with self.subTest(update=update), self.assertRaises(InputError):
                validate_contract(obj)
        obj = fixture()
        obj["expected"][0].pop("required_claim")
        with self.assertRaises(InputError):
            validate_contract(obj)

    def test_duplicates_by_full_identity(self):
        obj = fixture()
        obj["expected"].append(dict(obj["expected"][0],required_claim=False))
        with self.assertRaisesRegex(InputError,"duplicate"):
            validate_contract(obj)

    def test_raw_hash_and_strict_json(self):
        raw = json.dumps(fixture(), ensure_ascii=True).encode() + b"\n"
        with patch("pathlib.Path.open",return_value=io.BytesIO(raw)):
            contract,digest = load_contract("contract.json")
        self.assertEqual(contract,fixture())
        self.assertEqual(digest,sha256(raw).hexdigest())
        for bad in (raw.replace(b'"schema_version": 1',b'"schema_version": 1,"schema_version": 1'),
                    raw.replace(b'"required_claim": true',b'"required_claim": true,"required_claim": false'),
                    b"\xff",b" "*(1024*1024+1),b'{"schema_version":NaN}',
                    b'{"schema_version":'+b"9"*5000+b"}"):
            with patch("pathlib.Path.open",return_value=io.BytesIO(bad)):
                with self.assertRaises(InputError):
                    load_contract("bad.json")
