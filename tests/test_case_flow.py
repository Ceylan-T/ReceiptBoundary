"""The same portable case must produce the same decisions offline and in Studio."""
import json
from pathlib import Path
import unittest

from receiptboundary.audit import InputError
from receiptboundary.case import pack, load
from receiptboundary.replay import demo_bundle
from receiptboundary.studio import _process

ROOT = Path(__file__).resolve().parents[1] / "src/receiptboundary/demo"


class CaseFlow(unittest.TestCase):
    def setUp(self):
        self.raw = pack(*[(ROOT / p).read_bytes() for p in (
            "agent.jsonl", "receipts.jsonl", "baseline-agent.jsonl",
            "baseline-receipts.jsonl", "traces.json")])

    def test_roundtrip(self):
        from_browser = json.loads(_process(json.dumps({"case": self.raw.decode()}).encode()))
        self.assertEqual(from_browser, load(self.raw))
        self.assertEqual(from_browser, demo_bundle())
        tree = from_browser["current"]["telemetry"]["tree"]
        self.assertEqual(len(tree["nodes"]), 6)
        self.assertEqual(tree["nodes"][0]["uncovered_ns"], "400")
        self.assertTrue(from_browser["gate"]["blocked"])

    def test_invalid_envelope_does_not_fall_back_to_raw(self):
        tampered = json.loads(self.raw)
        tampered["current"]["receipts"]["sha256"] = "a" * 64
        for body in [{"case": json.dumps(tampered)}, {"case": None},
                     {"case": self.raw.decode(), "receipts": "", "agent": ""}]:
            with self.assertRaises(InputError):
                _process(json.dumps(body).encode())
