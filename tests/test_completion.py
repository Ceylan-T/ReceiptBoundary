"""Independent completion-contract cases: omissions aren't successful outputs."""
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from receiptboundary import audit, audit_artifacts, InputError
from receiptboundary.artifacts import _check_platform
from receiptboundary.completion import assess, assess_exports
from test_audit import D, E, event, export


def expected(output_id="out.csv", *, run_id="run-1", required_claim=True, digest=D):
    result = dict(run_id=run_id, operation_id="op-1", output_id=output_id,
                  required_claim=required_claim)
    if digest is not None:
        result["digest"] = digest
    return result


def contract(*entries, unexpected="reject"):
    return dict(schema_version=1, unexpected=unexpected, expected=list(entries))


def completed():
    return audit(export(event(1, "intent"), event(3, "claim")),
                 export(event(2, "effect")))


def index(r):
    return {(e["identity"]["run_id"], e["identity"]["output_id"]): e for e in r["entries"]}


class CompletionTests(unittest.TestCase):
    def test_omitted_intent_not_found_by_core_audit(self):
        report = completed()
        self.assertFalse(report["has_findings"])
        before = copy.deepcopy(report)
        result = assess(report, contract(expected(), expected("omitted.csv")))
        self.assertFalse(result["complete"])
        self.assertEqual(result["counts"]["met"], 1)
        missing = index(result)[("run-1", "omitted.csv")]
        self.assertEqual(missing["status"], "not_met")
        self.assertIn("MISSING_INTENT", missing["codes"])
        self.assertIn("REQUIRED_CLAIM_MISSING", missing["codes"])
        self.assertNotIn("END_UNSUPPORTED", missing["codes"])
        self.assertEqual(before, report)

    def test_receipt_only_exports_and_empty(self):
        policy = contract(expected())
        for receipts in (b"", export(event(1,"effect"))):
            with self.subTest(receipts=receipts):
                result = assess_exports(b"", receipts, policy)
                self.assertFalse(result["complete"])
                row = index(result)[("run-1","out.csv")]
                self.assertIn("MISSING_INTENT", row["codes"])
                if receipts:
                    self.assertIn("ORPHAN_RECEIPT", row["codes"])
                    self.assertTrue(row["evidence"])
                else:
                    self.assertFalse(row["evidence"])
        with self.assertRaises(InputError):
            assess_exports(export(event(1,"claim")), b"", policy)

    def test_claim_requirement_and_optional_anomaly(self):
        report = audit(export(event(1,"intent")), export(event(2,"effect")))
        self.assertFalse(report["has_findings"])
        required = assess(report, contract(expected()))
        self.assertIn("REQUIRED_CLAIM_MISSING", required["entries"][0]["codes"])
        optional = assess(report, contract(expected(required_claim=False)))
        self.assertTrue(optional["complete"])
        bad = audit(export(event(1,"intent"), event(3,"claim",digest=E)),
                    export(event(2,"effect")))
        result = assess(bad, contract(expected(required_claim=False)))
        self.assertFalse(result["complete"])
        self.assertIn("CLAIM_UNSUPPORTED", result["entries"][0]["codes"])

    def test_late_effect_vs_permanently_unsupported(self):
        report = audit(export(event(1,"intent"),event(2,"claim")),
                       export(event(3,"effect")))
        row = assess(report, contract(expected()))["entries"][0]
        self.assertIn("LATE_EVIDENCE",row["codes"])
        self.assertNotIn("END_UNSUPPORTED",row["codes"])
        report = audit(export(event(1,"intent"),event(2,"claim")), b"")
        row = assess(report, contract(expected()))["entries"][0]
        self.assertIn("END_UNSUPPORTED",row["codes"])
        self.assertIn("CLAIM_UNSUPPORTED",row["codes"])

    def test_expected_digest_mismatch_overrides_core_clean(self):
        report = completed()
        self.assertTrue(assess(report, contract(expected(digest=None)))["complete"])
        r = assess(report, contract(expected(digest=E)))
        self.assertFalse(r["complete"])
        row = r["entries"][0]
        self.assertIn("DIGEST_MISMATCH", row["codes"])
        self.assertEqual(row["intent_digest"],D)
        self.assertEqual(row["expected_digest"],E)

    def test_across_runs_and_unexpected(self):
        report = completed()
        p = contract(expected(run_id="run-2"), unexpected="allow")
        r = assess(report,p)
        self.assertFalse(r["complete"])
        rows = index(r)
        self.assertEqual(rows[("run-1","out.csv")]["status"],"unexpected_allowed")
        self.assertIn("MISSING_INTENT",rows[("run-2","out.csv")]["codes"])
        report = audit(export(event(1,"intent"),event(3,"claim"),
                              event(4,"intent",run_id="other")),
                       export(event(2,"effect")))
        # A defect in an explicitly out-of-scope identity cannot satisfy nor
        # invalidate this expected output if policy allows unexpected scope.
        r = assess(report,contract(expected(),unexpected="allow"))
        self.assertTrue(r["complete"])
        r = assess(report,contract(expected(),unexpected="reject"))
        self.assertFalse(r["complete"])
        self.assertIn("UNEXPECTED_IDENTITY",index(r)[("other","out.csv")]["codes"])

    def test_delivery_identity_distinction(self):
        receipts = export(event(2,"effect"),event(3,"effect"))
        agent = export(event(1,"intent"),event(4,"claim"))
        self.assertTrue(assess(audit(agent,receipts),contract(expected()))["complete"])
        receipts = export(event(2,"effect"),event(3,"effect",effect_id="second"))
        result = assess(audit(agent,receipts),contract(expected()))
        self.assertFalse(result["complete"])
        self.assertIn("END_UNSUPPORTED",result["entries"][0]["codes"])

    def test_v2_artifact_receipt_still_requires_bytes(self):
        try:
            _check_platform()
        except InputError:
            self.skipTest("descriptor-root artifact checks unavailable")
        fixtures = Path(__file__).resolve().parents[1] / "examples"
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            paths = [root / name for name in ("artifact-agent.jsonl","artifact-receipts.jsonl",
                                              "artifact-manifest.json")]
            for path in paths:
                shutil.copyfile(fixtures / path.name, path)
            shutil.copytree(fixtures / "artifacts",root / "artifacts")
            report = audit_artifacts(*paths,root / "artifacts")
            o = report["outputs"][0]
            rule = {**o["identity"],"required_claim":True,"digest":o["intent"]["digest"]}
            self.assertTrue(assess(report,contract(rule))["complete"])
            (root / "artifacts" / "plate-result.csv").write_bytes(b"altered")
            report = audit_artifacts(*paths,root / "artifacts")
            r = assess(report,contract(rule))
            self.assertFalse(r["complete"])
            self.assertIn("ARTIFACT_UNVERIFIED", r["entries"][0]["codes"])
