import copy
from pathlib import Path
import unittest

from receiptboundary import audit
from receiptboundary.triage import triage

DEMO = Path(__file__).resolve().parents[1] / "src/receiptboundary/demo"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class TriageTests(unittest.TestCase):
    def report(self, prefix=""):
        return audit((DEMO / (prefix + "agent.jsonl")).read_bytes(),
                     (DEMO / (prefix + "receipts.jsonl")).read_bytes())

    def test_demo_and_baseline(self):
        report = self.report()
        before = copy.deepcopy(report)
        findings = triage(report)
        self.assertEqual(report, before)
        self.assertEqual(triage(report), findings)
        self.assertFalse(triage(self.report("baseline-"))["findings"])
        self.assertEqual(findings["counts"], {"high": 4, "medium": 1})
        self.assertEqual(
            [(f["code"], f["identity"]["output_id"], f["claim_seq"]) for f in findings["findings"]],
            [("MULTIPLE_EFFECT_IDS", "results.csv", None),
             ("MULTIPLE_EFFECT_IDS", "results.csv", 12),
             ("NO_RECEIPT", "report.txt", None),
             ("NO_RECEIPT", "report.txt", 17),
             ("LATE_EVIDENCE", "summary.csv", 7)])
        late = findings["findings"][-1]
        self.assertEqual([e["seq"] for e in late["evidence"]], [5, 7, 8])

    def test_redelivery(self):
        a = (EXAMPLES / "agent-early.jsonl").read_bytes()
        r = (EXAMPLES / "early-receipts.jsonl").read_bytes()
        import json
        events = [json.loads(line) for line in r.splitlines()]
        events.append(dict(events[-1], seq=100))
        r = b"\n".join(json.dumps(e).encode() for e in events)
        report = audit(a, r)
        self.assertEqual(triage(report)["findings"], [])

    def test_support_lost_and_artifacts(self):
        report = self.report("baseline-")
        first = report["outputs"][0]
        end = first["claims"][0]["by_end"]
        end["supported"] = False
        end["multiple_effect_ids"] = True
        report["schema_version"] = 2
        report["artifact_verification"] = {"entries": [
            {"identity": dict(first["identity"], effect_id="abc"), "status": status,
             "receipt_evidence": [first["by_end"]["matching_effects"][0]["evidence"][0]]}
            for status in ("matching", "missing", "unmapped", "mismatched", "receipt_conflict")
        ]}
        codes = [f["code"] for f in triage(report)["findings"]]
        self.assertCountEqual(codes, ["MULTIPLE_EFFECT_IDS", "SUPPORT_LOST", "ARTIFACT_MISSING",
                                      "ARTIFACT_UNMAPPED", "ARTIFACT_MISMATCHED",
                                      "ARTIFACT_RECEIPT_CONFLICT"])

    def test_bounds_and_no_mutation(self):
        report = self.report()
        output = report["outputs"][2]
        for snap in (output["by_end"], output["claims"][0]["at_claim"],
                     output["claims"][0]["by_end"]):
            snap["digest_mismatches"] = [
                {"source": "receipt", "line": i, "seq": 100+i} for i in range(40)]
        snapshot = copy.deepcopy(report)
        findings = triage(report)["findings"]
        self.assertEqual(snapshot, report)
        mismatches = [f for f in findings if f["code"] == "DIGEST_MISMATCH"]
        self.assertEqual(len(mismatches), 2)
        self.assertTrue(all(len(f["evidence"]) == 32 for f in mismatches))
        self.assertEqual([f["evidence_omitted"] for f in mismatches], [9, 10])

    def test_unmatched_and_identity_conflict(self):
        import json
        a = (DEMO / "baseline-agent.jsonl").read_bytes()
        r = (DEMO / "baseline-receipts.jsonl").read_bytes()
        first = json.loads(r.splitlines()[0])
        r += json.dumps(dict(first, seq=100, output_id="unknown")).encode() + b"\n"
        findings = triage(audit(a, r))["findings"]
        self.assertIn("UNMATCHED_RECEIPT", [f["code"] for f in findings])
        conflicts = [f for f in findings if f["code"] == "EFFECT_ID_CONFLICT"]
        self.assertTrue(conflicts)
        self.assertTrue(any(ref["seq"] == 100 for f in conflicts for ref in f["evidence"]))

    def test_schema(self):
        with self.assertRaises(ValueError):
            triage({"schema_version": 99})
