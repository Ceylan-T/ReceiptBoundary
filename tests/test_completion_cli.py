"""Synthetic expected completion CLI integration and fail-closed empty input."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


DEMO=Path(__file__).resolve().parents[1]/"src"/"receiptboundary"/"demo"


class CompletionCLITests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.agent=root/"agent.jsonl"
        self.receipts=root/"receipts.jsonl"
        self.contract=root/"contract.json"
        self.agent.write_bytes((DEMO/"baseline-agent.jsonl").read_bytes())
        self.receipts.write_bytes((DEMO/"baseline-receipts.jsonl").read_bytes())
        expected=[]
        for line in self.agent.read_text().splitlines():
            event=json.loads(line)
            if event["kind"]=="intent":
                expected.append({k:event[k] for k in ("run_id","operation_id","output_id","digest")}
                                | {"required_claim":True})
        self.expected=expected
        self.write_contract()

    def write_contract(self):
        self.contract.write_text(json.dumps({"schema_version":1,"unexpected":"reject",
                                             "expected":self.expected}),encoding="utf-8")

    def run_cli(self,*extra):
        return subprocess.run([sys.executable,"-m","receiptboundary.completion_cli","--agent",str(self.agent),
                               "--receipts",str(self.receipts),"--contract",str(self.contract),*extra],
                              capture_output=True,timeout=10)

    def test_complete_and_hashes(self):
        r=self.run_cli()
        self.assertEqual(r.returncode,0,r.stderr)
        report=json.loads(r.stdout)
        self.assertTrue(report["complete"])
        self.assertEqual(report["contract_sha256"],sha256(self.contract.read_bytes()).hexdigest())
        self.assertEqual(report["input_sha256"]["agent"],sha256(self.agent.read_bytes()).hexdigest())
        self.assertEqual(report["input_sha256"]["receipt"],sha256(self.receipts.read_bytes()).hexdigest())
        html=self.run_cli("--format","html")
        self.assertEqual(html.returncode,0,html.stderr)
        self.assertIn(b"<html",html.stdout.lower())

    def test_empty_exports_do_not_vacuously_pass(self):
        self.agent.write_bytes(b"")
        self.receipts.write_bytes(b"")
        result=self.run_cli()
        self.assertEqual(result.returncode,1,result.stderr)
        report=json.loads(result.stdout)
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["not_met"],len(self.expected))
        self.assertTrue(all(entry["status"]=="not_met" for entry in report["entries"]))

    def test_additional_missing_intent_fails(self):
        self.expected.append({"run_id":"baseline","operation_id":"export","output_id":"unseen",
                              "required_claim":False})
        self.write_contract()
        result=self.run_cli()
        self.assertEqual(result.returncode,1,result.stderr)
        report=json.loads(result.stdout)
        self.assertEqual(report["counts"]["not_met"],1)

    def test_invalid_no_report(self):
        r=self.run_cli("--receipts",str(self.agent))
        self.assertEqual(r.returncode,2,r.stderr)
        self.assertFalse(r.stdout)
        self.contract.write_text('{"schema_version":1,"schema_version":1}')
        r=self.run_cli()
        self.assertEqual(r.returncode,2,r.stderr)
        self.assertFalse(r.stdout)
        self.write_contract()
        self.agent.write_bytes(b'{"kind":"claim"}\n')
        r=self.run_cli()
        self.assertEqual(r.returncode,2,r.stderr)
        self.assertFalse(r.stdout)
