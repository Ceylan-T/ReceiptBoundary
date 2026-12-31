"""Cross-feature checks: replay, studio, privacy, collector, regression gate."""
import json
from pathlib import Path
import unittest

from receiptboundary.capture import Capture, digest_bytes
from receiptboundary.replay import build_bundle, demo_bundle, enrich, render
from receiptboundary.studio import _process

ROOT = Path(__file__).resolve().parents[1]


def example(run, late):
    capture = Capture(run)
    value = digest_bytes(b"synthetic")
    capture.agent.intent("op", "private-project.csv", value)
    capture.agent.tool("op", "private-project.csv", "attempt", "api_completed")
    if late:
        capture.agent.claim("op", "private-project.csv", value)
    capture.observer.effect("op", "private-project.csv", "private-store", value)
    if not late:
        capture.agent.claim("op", "private-project.csv", value)
    return capture.snapshot()


class WorkflowTests(unittest.TestCase):
    def test_export_to_studio(self):
        current = example("private-run", True)
        good = example("reference", False)
        result = json.loads(_process(json.dumps({
            "agent": current[0].decode(), "receipts": current[1].decode(),
            "baseline_agent": good[0].decode(), "baseline_receipts": good[1].decode(),
        }).encode()))
        self.assertTrue(result["gate"]["blocked"])
        lane = result["current"]
        self.assertIn("LATE_EVIDENCE", [f["code"] for f in lane["triage"]["findings"]])
        self.assertNotIn("private-", lane["incident_markdown"])
        self.assertEqual(lane["report"], build_bundle(*current)["report"])
        self.assertFalse(enrich(dict(current=build_bundle(*good),
                                    baseline=build_bundle(*current)))["gate"]["blocked"])

    def test_telemetry_cannot_change_verdict(self):
        pair = demo_bundle()
        lane = pair["current"]
        self.assertTrue(pair["gate"]["blocked"])
        self.assertGreater(lane["telemetry"]["summary"]["matched"], 0)
        self.assertNotIn("__BUNDLE__", render(pair))
        def lines(receipt):
            return "".join(json.dumps(e) + "\n" for e in lane["events"]
                           if (e["kind"] == "effect") == receipt)
        files = {"agent": lines(False), "receipts": lines(True)}
        plain = json.loads(_process(json.dumps(files).encode()))["current"]
        files["otel"] = (ROOT / "examples/traces.json").read_text(encoding="utf-8")
        traced = json.loads(_process(json.dumps(files).encode()))["current"]
        self.assertEqual(traced.pop("telemetry"), lane["telemetry"])
        self.assertEqual(plain, traced)

    def test_multi_run_does_not_silently_pass(self):
        a, b = example("first", False)
        lane = build_bundle(a, b.replace(b"first", b"other"))
        result = enrich(dict(current=lane, baseline=build_bundle(a, b)))
        self.assertIsNone(result["gate"]["blocked"])
        self.assertTrue(result["gate"]["unavailable"])
