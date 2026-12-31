"""Gate checks compare independently audited exports, never producer claims alone."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from receiptboundary.audit import audit, InputError
from receiptboundary.gate import compare_reports


DEMO = Path(__file__).resolve().parents[1] / "src/receiptboundary/demo"


def load(name):
    return [json.loads(line) for line in (DEMO / name).read_bytes().splitlines()]


def rows(events):
    return b"".join((json.dumps(event) + "\n").encode() for event in events)


def report(agent, receipts):
    return audit(rows(agent), rows(receipts))


class GateTests(unittest.TestCase):
    def setUp(self):
        self.a = load("baseline-agent.jsonl")
        self.r = load("baseline-receipts.jsonl")
        self.baseline = report(self.a, self.r)
        self.incident = report(load("agent.jsonl"), load("receipts.jsonl"))

    def test_no_change_or_improvement(self):
        for baseline, current in ((self.baseline, self.baseline),
                                  (self.incident, self.incident),
                                  (self.incident, self.baseline)):
            self.assertFalse(compare_reports(current, baseline)["blocked"])

    def test_demo_regression(self):
        gate = compare_reports(self.incident, self.baseline)
        self.assertTrue(gate["blocked"])
        self.assertEqual({row["output_id"] for row in gate["regressions"]},
                         {"summary.csv", "results.csv", "report.txt"})
        self.assertEqual(gate["coverage_losses"], [])
        self.assertEqual(gate["input_sha256"]["current"], self.incident["input_sha256"])

    def test_receipt_redelivery_and_renaming(self):
        for e in self.a + self.r:
            e["run_id"] = "other-run"
            if e["kind"] == "tool_outcome":
                e["attempt_id"] = "other-attempt"
                e["outcome"] = "timeout"
            elif e["kind"] == "effect":
                e["effect_id"] = "other-" + e["effect_id"]
        self.r.append(dict(self.r[-1], seq=17))
        gate = compare_reports(report(self.a, self.r), self.baseline)
        self.assertFalse(gate["blocked"])

    def test_claim_removed_and_output_removed(self):
        self.a = [e for e in self.a if e["output_id"] != "report.txt"
                  and not (e["output_id"] == "index.json" and e["kind"] == "claim")]
        self.r = [e for e in self.r if e["output_id"] != "report.txt"]
        gate = compare_reports(report(self.a, self.r), self.baseline)
        self.assertTrue(gate["blocked"])
        self.assertEqual([row["code"] for row in gate["coverage_losses"]],
                         ["CLAIM_COUNT_DECREASED", "OUTPUT_REMOVED"])

    def test_unmatched_receipt_redelivery(self):
        orphan = dict(self.r[-1], seq=17, output_id="orphan", effect_id="extra")
        old = report(self.a, self.r + [orphan])
        new = report(self.a, self.r + [orphan, dict(orphan, seq=18)])
        self.assertFalse(compare_reports(new, old)["blocked"])
        distinct = report(self.a, self.r + [orphan, dict(orphan, seq=18, effect_id="extra-2")])
        self.assertTrue(compare_reports(distinct, old)["blocked"])

    def test_improvement_cannot_offset_regression(self):
        old = report(self.a, self.r[1:])
        new = report(self.a, self.r[:-1])
        gate = compare_reports(new, old)
        self.assertTrue(gate["blocked"])
        self.assertEqual({row["output_id"] for row in gate["regressions"]}, {"report.txt"})
        self.assertEqual({row["output_id"] for row in gate["resolved"]}, {"index.json"})

    def test_ambiguous_run_or_schema(self):
        for x in self.a + self.r:
            if x["output_id"] == "index.json":
                x["run_id"] = "second-run"
        with self.assertRaisesRegex(InputError, "exactly one run"):
            compare_reports(report(self.a, self.r), self.baseline)
        with self.assertRaisesRegex(InputError, "schema v1"):
            compare_reports(dict(self.baseline, schema_version=2), self.baseline)

    def test_claim_count_increase_detects_more_same_fault(self):
        r = self.r[1:]
        old = report(self.a, r)
        self.a.append(dict(self.a[2], seq=17))
        gate = compare_reports(report(self.a, r), old)
        self.assertTrue(gate["blocked"])
        self.assertTrue(any(x["output_id"] == "index.json" and
                            x["current_count"] > x["baseline_count"] > 0
                            for x in gate["regressions"]))

    def test_cli(self):
        cmd = [sys.executable, "-m", "receiptboundary.gate", "--format", "json",
               "--baseline-agent", DEMO / "baseline-agent.jsonl",
               "--baseline-receipts", DEMO / "baseline-receipts.jsonl"]
        for prefix, expected in (("", 1), ("baseline-", 0)):
            p = subprocess.run(cmd + ["--agent", DEMO / (prefix + "agent.jsonl"),
                                      "--receipts", DEMO / (prefix + "receipts.jsonl")],
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, expected, p.stderr)
            self.assertEqual(json.loads(p.stdout)["blocked"], bool(expected))
        p = subprocess.run(cmd + ["--agent", DEMO / "agent.jsonl",
                                  "--receipts", DEMO / "agent.jsonl"],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(p.stdout)
        self.assertIn("separate files", p.stderr)
