import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from receiptboundary import audit
from receiptboundary.audit import InputError
from receiptboundary.history import history, render_html

DEMO = Path(__file__).resolve().parents[1] / "src/receiptboundary/demo"


def raw(prefix=""):
    return [(DEMO / (prefix + name + ".jsonl")).read_bytes()
            for name in ("agent", "receipts")]


def rewrite(exports, run_id, *, remove_output=None, remove_claim=None):
    rewritten = []
    for export in exports:
        records = []
        for line in export.splitlines():
            event = json.loads(line)
            if event["output_id"] == remove_output or (
                event["output_id"] == remove_claim and event["kind"] == "claim"
            ):
                continue
            event["run_id"] = run_id
            records.append(json.dumps(event))
        rewritten.append("\n".join(records).encode())
    return rewritten


class HistoryTests(unittest.TestCase):
    def test_coverage_and_duplicates(self):
        baseline, incident = audit(*raw("baseline-")), audit(*raw())
        second = audit(*rewrite(raw(), "second"))
        absent = audit(*rewrite(raw("baseline-"), "absent", remove_output="summary.csv"))
        no_claim = audit(*rewrite(raw("baseline-"), "no_claim", remove_claim="summary.csv"))
        report = history([baseline, incident, incident, second, absent, no_claim])
        self.assertEqual([r["position"] for r in report["runs"]], [1, 2, 3, 4, 5])
        self.assertEqual(report["skipped_repeated_imports"], [
            {"run_id": "incident", "supplied_position": 3}
        ])
        late = next(g for g in report["groups"] if g["code"] == "LATE_EVIDENCE")
        self.assertEqual(late["counts_by_run"], [0, 1, 1, None, None])
        self.assertEqual(late["affected_runs"], 2)
        self.assertEqual(late["eligible_runs"], 3)
        self.assertEqual(late["finding_instances"], 2)
        self.assertEqual(late["first_observed_position"], 2)
        self.assertEqual(late["last_observed_position"], 3)
        self.assertEqual(late["uncovered_runs"], 2)
        self.assertIn('class="absent">—', render_html(report))

    def test_duplicate_does_not_hide_conflicting_export(self):
        a, r = raw()
        with self.assertRaisesRegex(InputError, "same run ID"):
            history([audit(a, r), audit(a, r), audit(a + b"\n", r)])

    def test_orphan_redelivery(self):
        a, r = raw("baseline-")
        event = json.loads(r.splitlines()[0])
        event.update(output_id="unmatched", seq=99, effect_id="orphan-id")
        r += b"\n" + json.dumps(event).encode() + b"\n"
        r += json.dumps(dict(event, seq=100)).encode()
        report = history([audit(a, r)])
        group = next(g for g in report["groups"] if g["code"] == "UNMATCHED_RECEIPT")
        self.assertEqual(group["counts_by_run"], [1])

    def test_multi_run_rejected(self):
        a, r = raw()
        first = json.loads(a.splitlines()[0])
        first.update(seq=99, run_id="other")
        a += b"\n" + json.dumps(first).encode()
        with self.assertRaises(InputError):
            history([audit(a, r)])

    def test_escapes_untrusted_identifiers(self):
        report = history([audit(*rewrite(raw(), '<script>alert("bad")</script>'))])
        html = render_html(report)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_empty_limits_and_clean(self):
        report = audit(*raw("baseline-"))
        self.assertEqual(history([report])["groups"], [])
        self.assertIn("No findings observed", render_html(history([report])))
        with self.assertRaises(InputError):
            history([])
        with patch("receiptboundary.history.MAX_PAIRS", 1):
            with self.assertRaises(InputError):
                history([report, report])
        with patch("receiptboundary.history.MAX_CELLS", 0):
            with self.assertRaises(InputError):
                history([audit(*raw())])

    def test_cli(self):
        cmd = [sys.executable, "-m", "receiptboundary.history", "--pair",
               str(DEMO / "baseline-agent.jsonl"), str(DEMO / "baseline-receipts.jsonl"),
               "--pair", str(DEMO / "agent.jsonl"), str(DEMO / "receipts.jsonl")]
        result = subprocess.run(cmd, capture_output=True, check=True, text=True)
        self.assertEqual(len(json.loads(result.stdout)["runs"]), 2)
        result = subprocess.run(cmd + ["--format", "html"], capture_output=True,
                                check=True, text=True)
        self.assertIn("<table>", result.stdout)
        result = subprocess.run(cmd + ["--pair", str(DEMO / "agent.jsonl"),
                                       str(DEMO / "agent.jsonl")],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
