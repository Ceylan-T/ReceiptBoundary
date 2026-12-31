"""Offline replay packaging, integrity, and CLI behavior."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from receiptboundary import replay
from receiptboundary.audit import InputError, audit


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
AGENT = EXAMPLES / "agent.jsonl"
RECEIPTS = EXAMPLES / "receipts.jsonl"
CURRENT = ["--agent", AGENT, "--receipts", RECEIPTS]
REF = ["--baseline-agent", AGENT, "--baseline-receipts", RECEIPTS]


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve() / "replay.html"

    def run_cli(self, *args, status):
        result = subprocess.run([sys.executable, "-m", "receiptboundary.replay",
                                 "--output", self.output, *args],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, status, result.stderr)
        if status == 2:
            self.assertTrue(result.stderr)
            self.assertFalse(result.stdout)
        return result

    def test_original_events_and_report(self):
        a, r = AGENT.read_bytes(), RECEIPTS.read_bytes()
        lane = replay.build_bundle(a, r)
        self.assertEqual(lane["report"], audit(a, r))
        rows = [json.loads(line) for raw in (a, r) for line in raw.splitlines()]
        self.assertEqual(lane["events"], sorted(rows, key=lambda e: e["seq"]))

    def test_inert_script_data_round_trip(self):
        identifier = "</script><script>alert(1)</script>&雪__BUNDLE__"
        a = AGENT.read_bytes().replace(b"result.csv", identifier.encode())
        pair = {"current": replay.build_bundle(a, b""), "baseline": None}
        with patch.object(replay, "files") as package:
            package.return_value.joinpath.return_value.read_text.return_value = "__BUNDLE__"
            encoded = replay.render(pair)
        self.assertNotIn("<", encoded)
        self.assertNotIn("&", encoded)
        self.assertEqual(json.loads(encoded), pair)

    def test_refuse_precision_loss(self):
        a = json.loads(AGENT.read_bytes().splitlines()[0])
        a["seq"] = 2**53
        with self.assertRaisesRegex(InputError, "safe integer"):
            replay.build_bundle(json.dumps(a).encode(), b"")

    def test_bound_work(self):
        for cap in ("MAX_EXPORT_BYTES", "MAX_EVENTS", "MAX_WORK"):
            with self.subTest(cap=cap), patch.object(replay, cap, 0):
                with self.assertRaises(InputError):
                    replay.build_bundle(AGENT.read_bytes(), RECEIPTS.read_bytes())

    def test_demo_cli(self):
        pair = replay.demo_bundle()
        self.assertTrue(pair["current"]["report"]["has_findings"])
        self.assertFalse(pair["baseline"]["report"]["has_findings"])
        self.run_cli("--demo", status=1)
        self.assertEqual(self.output.read_text(encoding="utf-8"), replay.render(pair))
        self.assertNotIn("__BUNDLE__", self.output.read_text(encoding="utf-8"))

    def test_baseline_does_not_set_exit_status(self):
        self.run_cli("--agent", EXAMPLES / "agent-early.jsonl",
                     "--receipts", EXAMPLES / "early-receipts.jsonl", *REF, status=0)
        self.assertIn('"baseline":{"events":', self.output.read_text(encoding="utf-8"))

    def test_single_bundle(self):
        self.run_cli(*CURRENT, status=1)
        self.assertIn('"baseline":null', self.output.read_text(encoding="utf-8"))

    def test_artifact_report(self):
        try:
            replay._check_platform()
        except InputError as exc:
            self.skipTest(str(exc))
        self.run_cli("--agent", EXAMPLES / "artifact-agent.jsonl",
                     "--receipts", EXAMPLES / "artifact-receipts.jsonl",
                     "--artifact-manifest", EXAMPLES / "artifact-manifest.json",
                     "--artifact-root", EXAMPLES / "artifacts", status=0)
        self.assertIn('"status":"matching"', self.output.read_text(encoding="utf-8"))

    def test_no_overwrite(self):
        self.output.write_bytes(b"keep")
        self.run_cli(*CURRENT, status=2)
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_bad_inputs_leave_no_output(self):
        for case in ([], ["--demo", *CURRENT], ["--agent", AGENT, "--receipts", AGENT],
                     [*CURRENT, "--baseline-agent", AGENT],
                     [*CURRENT, "--artifact-root", EXAMPLES],
                     [*CURRENT, "--baseline-agent", RECEIPTS, "--baseline-receipts", AGENT]):
            with self.subTest(case=case):
                self.run_cli(*case, status=2)
                self.assertFalse(self.output.exists())
