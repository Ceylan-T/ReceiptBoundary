"""Offline OTLP adapter regressions, with actual demo attempt keys."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from receiptboundary import otel
from receiptboundary.audit import InputError
from receiptboundary.replay import demo_bundle

ROOT = Path(__file__).resolve().parents[1]
TRACE = ROOT / "examples/traces.json"


class OtelTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(TRACE.read_bytes())
        self.spans = self.doc["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.events = demo_bundle()["current"]["events"]

    def run_trace(self):
        return otel.telemetry(json.dumps(self.doc).encode(), self.events)

    def test_demo(self):
        r = self.run_trace()
        self.assertEqual([s["matched_seq"] for s in r["spans"]], [2, 6, 10, 11, 16, None])
        self.assertEqual(r["summary"]["errors"], 2)
        self.assertEqual(r["spans"][2]["duration_ns"], "5000000000")
        self.assertEqual(r["summary"]["matched"], 5)

    def test_context_redaction(self):
        self.spans[0]["name"] = "DO NOT LEAK"
        self.spans[0]["status"]["message"] = "DO NOT LEAK"
        self.spans[0]["attributes"].append(
            {"key": "gen_ai.input.messages", "value": {"stringValue": "DO NOT LEAK"}})
        self.assertNotIn("DO NOT LEAK", json.dumps(self.run_trace()))
        self.assertNotIn("receipt", self.run_trace()["spans"][0])

    def test_unmapped_unmatched_and_ambiguous(self):
        self.spans[0]["attributes"] = []
        self.spans[1]["attributes"][0]["value"]["stringValue"] = "another-run"
        self.events += [copy.deepcopy(next(e for e in self.events if e["seq"] == 10))]
        r = self.run_trace()
        self.assertEqual([s["match"] for s in r["spans"][:3]],
                         ["unmapped", "unmatched", "ambiguous"])

    def test_duplicate_span(self):
        self.spans.append(copy.deepcopy(self.spans[0]))
        with self.assertRaisesRegex(InputError, "duplicate"):
            self.run_trace()

    def test_jsonl(self):
        self.doc["resourceSpans"][0]["scopeSpans"][0]["spans"] = self.spans[:1]
        first = json.dumps(self.doc)
        self.doc["resourceSpans"][0]["scopeSpans"][0]["spans"] = self.spans[1:]
        second = json.dumps(self.doc)
        r = otel.telemetry((first + "\n" + second + "\n").encode(), self.events)
        self.assertEqual(r["summary"]["total"], 6)

    def test_clock_skew_and_precision(self):
        self.spans[0]["startTimeUnixNano"] = 2**64-1
        self.spans[0]["endTimeUnixNano"] = str(2**64-2)
        r = self.run_trace()
        self.assertEqual(r["spans"][0]["duration_ns"], "-1")
        self.assertEqual(r["summary"]["clock_skew"], 1)
        self.spans[0]["endTimeUnixNano"] = 2**64
        with self.assertRaisesRegex(InputError, "uint64"):
            self.run_trace()

    def test_limits(self):
        with patch.object(otel, "MAX_SPANS", 0), self.assertRaisesRegex(InputError, "span count"):
            self.run_trace()

    def test_public_cli(self):
        p = subprocess.run([sys.executable, "-m", "receiptboundary.otel", "--input", str(TRACE)],
                           capture_output=True, check=True)
        self.assertEqual(json.loads(p.stdout)["summary"]["unmapped"], 1)
        self.assertEqual(json.loads(p.stdout)["summary"]["unmatched"], 5)
