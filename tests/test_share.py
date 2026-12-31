"""Verify data minimization against genuine audit reports and the CLI."""
import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from receiptboundary.replay import demo_bundle
from receiptboundary.share import markdown


class ShareTests(unittest.TestCase):
    def setUp(self):
        self.report = demo_bundle()["current"]["report"]

    def test_demo_findings(self):
        out = markdown(self.report)
        self.assertIn("Intended outputs: 4", out)
        self.assertIn("Overall audit findings: yes", out)
        self.assertIn("at claim — No matching effect", out)
        self.assertIn("by end — Supported", out)
        self.assertIn("multiple effect IDs", out)
        self.assertIn("2 matching effect IDs, 2 matching receipt deliveries", out)
        self.assertIn("timeout: 1", out)
        self.assertNotIn("results.csv", out)
        self.assertNotIn("report.txt", out)
        self.assertNotIn("sha256:", out)
        self.assertNotIn("copy-1", out)

    def test_minimizes_all_free_text(self):
        marker = "SECR3T|<img>雪"
        original = markdown(self.report)
        def scrub_test(value, field=None):
            if isinstance(value, dict):
                return {k: scrub_test(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [scrub_test(v, field) for v in value]
            if isinstance(value, str) and field != "outcome":
                return marker
            return value
        modified = scrub_test(self.report)
        self.assertNotIn(marker, markdown(modified))
        self.assertEqual(original, markdown(modified))

    def test_unknown_values_never_render(self):
        self.report["outputs"][0]["tool_outcomes"][0]["outcome"] = "CONFIDENTIAL"
        self.assertNotIn("CONFIDENTIAL", markdown(self.report))
        self.assertIn("Tool outcomes: other: 1", markdown(self.report))

    def test_artifact_data_minimized(self):
        self.report["schema_version"] = 2
        identity = dict(self.report["outputs"][0]["identity"], effect_id="private-effect")
        self.report["artifact_verification"] = {
            "entries": [
                {"identity":identity, "path":"/private/path", "status":"missing"},
                {"identity":identity, "path":"/private/path2", "status":"mismatched"},
            ]
        }
        text = markdown(self.report)
        self.assertIn("Artifact verification at audit time: mismatched: 1, missing: 1", text)
        self.assertIn("Artifact status counts: mismatched: 1, missing: 1", text)
        self.assertNotIn("/private/", text)
        self.assertNotIn("private-effect", text)

    def test_redelivery_is_not_multiple_effects(self):
        snapshot = self.report["outputs"][0]["by_end"]
        evidence = snapshot["matching_effects"][0]["evidence"]
        evidence.append(copy.deepcopy(evidence[0]))
        text = markdown(self.report)
        self.assertIn("Supported; 1 matching effect IDs, 2 matching receipt deliveries", text)

    def test_clean_demo_reference(self):
        ref = demo_bundle()["baseline"]["report"]
        self.assertIn("Overall audit findings: no", markdown(ref))

    def test_cli_and_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "summary.md"
            cmd = [sys.executable, "-m", "receiptboundary.share", "--demo", "--output", str(path)]
            run = subprocess.run(cmd, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), markdown(self.report))
            linked = Path(directory) / "link.md"
            linked.symlink_to(path)
            cmd[-1] = str(linked)
            self.assertEqual(subprocess.run(cmd, capture_output=True, timeout=10).returncode, 2)
            self.assertEqual(path.read_text(encoding="utf-8"), markdown(self.report))
            cmd[-1] = str(path)
            self.assertEqual(subprocess.run(cmd, capture_output=True, timeout=10).returncode, 2)
            self.assertEqual(path.read_text(encoding="utf-8"), markdown(self.report))

    def test_cli_bad_input_no_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "summary.md"
            cmd = [sys.executable, "-m", "receiptboundary.share", "--output", str(path)]
            self.assertEqual(subprocess.run(cmd, capture_output=True, timeout=10).returncode, 2)
            self.assertFalse(path.exists())
