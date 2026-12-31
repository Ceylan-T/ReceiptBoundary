"""SARIF export uses physical source lines and protects diagnostic content."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from receiptboundary.audit import InputError, audit
from receiptboundary.replay import demo_bundle
from receiptboundary.sarif import to_sarif


DEMO = Path(__file__).resolve().parents[1] / "src/receiptboundary/demo"


class SarifTests(unittest.TestCase):
    def setUp(self):
        bundle = demo_bundle()
        self.incident = bundle["current"]["report"]
        self.clean = bundle["baseline"]["report"]

    def test_actual_findings_lines_and_severity(self):
        result = to_sarif(self.incident)["runs"][0]
        rules = {r["id"]: r for r in result["tool"]["driver"]["rules"]}
        late = next(r for r in result["results"] if r["ruleId"] == "LATE_EVIDENCE")
        primary = late["locations"][0]["physicalLocation"]
        claim = self.incident["outputs"][1]["claims"][0]["evidence"]
        self.assertEqual(primary["region"]["startLine"], claim["line"])
        self.assertNotEqual(claim["seq"], claim["line"])
        self.assertEqual(primary["artifactLocation"]["uri"], "agent.jsonl")
        self.assertEqual(late["level"], "warning")
        self.assertTrue(any(r["ruleId"] == "MULTIPLE_EFFECT_IDS" and r["level"] == "error"
                            for r in result["results"]))
        self.assertTrue(all(r["ruleId"] in rules for r in result["results"]))
        self.assertTrue(late["relatedLocations"])

    def test_clean(self):
        sarif = to_sarif(self.clean)
        self.assertEqual(sarif["version"], "2.1.0")
        self.assertEqual(sarif["runs"][0]["results"], [])

    def test_uri_validation_and_escaping(self):
        for path in ("../a.jsonl", "a/../b", "/absolute", "C:/absolute", "a\\b",
                     "a?b", "a#b", "./a", "a//b", "", "a\nb", "a/"):
            with self.subTest(path=path), self.assertRaises(InputError):
                to_sarif(self.incident, agent_uri=path)
        with self.assertRaises(InputError):
            to_sarif(self.incident, receipt_uri="agent.jsonl")
        label = "data/日志 100%.jsonl"
        sarif = to_sarif(self.incident, agent_uri=label)
        self.assertIn("data/%E6%97%A5%E5%BF%97%20100%25.jsonl", json.dumps(sarif))

    def test_redaction_and_unmatched(self):
        digest = "sha256:" + "b" * 64
        row = {"run_id": "sensitive-run", "operation_id": "sensitive-op",
               "output_id": "sensitive-output</script>", "digest": digest}
        def encode(x):
            return (json.dumps(x) + "\n").encode()
        report = audit(encode(dict(row, seq=1, kind="intent")),
                       encode(dict(row, seq=2, kind="effect",
                                   output_id="secret-extra", effect_id="secret-effect")))
        sarif = to_sarif(report)
        text = json.dumps(sarif, ensure_ascii=False)
        for token in ("sensitive-run", "sensitive-op", "sensitive-output",
                      "secret-extra", "secret-effect", digest):
            self.assertNotIn(token, text)
        orphan = next(result for result in sarif["runs"][0]["results"]
                      if result["ruleId"] == "UNMATCHED_RECEIPT")
        loc = orphan["locations"][0]["physicalLocation"]
        self.assertEqual(loc["artifactLocation"]["uri"], "receipts.jsonl")
        self.assertEqual(loc["region"]["startLine"], 1)
        self.assertEqual(orphan["level"], "warning")

    def test_deterministic(self):
        self.assertEqual(to_sarif(self.incident), to_sarif(self.incident))

    def test_cli(self):
        for prefix, expected in (("", 1), ("baseline-", 0)):
            cmd = [sys.executable, "-m", "receiptboundary.sarif",
                   "--agent", str(DEMO / (prefix + "agent.jsonl")),
                   "--receipts", str(DEMO / (prefix + "receipts.jsonl"))]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertEqual(bool(json.loads(result.stdout)["runs"][0]["results"]), bool(expected))
            self.assertEqual(result.stderr, "")
            bad = subprocess.run(cmd + ["--agent-uri", "../x"], capture_output=True,
                                 text=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(bad.stdout)
            self.assertTrue(bad.stderr)
