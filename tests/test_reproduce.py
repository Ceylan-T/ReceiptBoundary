"""End-to-end fault injection: inspect the actual files as well as the audit."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from receiptboundary import audit


ROOT = Path(__file__).resolve().parents[1]


class ReproductionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "capture"
        self.command = [sys.executable, str(ROOT / "examples/reproduce.py"), str(self.root)]
        subprocess.run(self.command, check=True)

    def read(self, name):
        return (self.root / (name + ".jsonl")).read_bytes()

    def test_snapshots(self):
        self.assertFalse(audit(self.read("baseline-agent"),
                               self.read("baseline-receipts"))["has_findings"])
        report = audit(self.read("agent"), self.read("receipts"))
        self.assertTrue(report["has_findings"])
        clean, late, duplicate, missing = report["outputs"]
        self.assertTrue(clean["claims"][0]["at_claim"]["supported"])
        self.assertFalse(late["claims"][0]["at_claim"]["supported"])
        self.assertTrue(late["by_end"]["supported"])
        self.assertEqual([item["outcome"] for item in duplicate["tool_outcomes"]],
                         ["timeout", "api_completed"])
        self.assertFalse(duplicate["claims"][0]["at_claim"]["supported"])
        self.assertTrue(duplicate["by_end"]["multiple_effect_ids"])
        self.assertEqual(len(duplicate["by_end"]["matching_effects"]), 2)
        self.assertFalse(duplicate["by_end"]["supported"])
        self.assertEqual(missing["tool_outcomes"][0]["outcome"], "tool_error")
        self.assertFalse(missing["by_end"]["matching_effects"])

    def test_files(self):
        for prefix in ("", "baseline-"):
            for line in self.read(prefix + "receipts").splitlines():
                row = json.loads(line)
                data = (self.root / row["effect_id"]).read_bytes()
                self.assertEqual(row["digest"], "sha256:" + sha256(data).hexdigest())
        copies = self.root / "incident/results.csv"
        self.assertEqual((copies / "copy-1").read_bytes(), (copies / "copy-2").read_bytes())
        self.assertTrue((self.root / "incident/report.txt").is_file())
        self.assertFalse((self.root / "incident/report.txt/copy-1").exists())

    def test_bundled_examples(self):
        for name in ("agent", "receipts", "baseline-agent", "baseline-receipts"):
            fixture = ROOT / "src/receiptboundary/demo" / (name + ".jsonl")
            self.assertEqual(fixture.read_bytes().splitlines(), self.read(name).splitlines())

    def test_no_overwrite(self):
        before = self.read("agent")
        result = subprocess.run(self.command, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.read("agent"), before)
