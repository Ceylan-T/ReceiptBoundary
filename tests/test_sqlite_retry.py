"""Exercise the real SQLite example, including rejection of changed payloads."""
import json
from pathlib import Path
import runpy
import sqlite3
from contextlib import closing
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from receiptboundary import audit
from receiptboundary.capture import digest_bytes
from receiptboundary.replay import build_bundle

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples" / "sqlite_retry.py"
DEMO = runpy.run_path(str(SCRIPT))


class SQLiteRetryTests(unittest.TestCase):
    def test_rollback_and_redelivery(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "rollback.sqlite"
            DEMO["create_store"](path, True)
            with closing(sqlite3.connect(path)) as db:
                db.execute("INSERT INTO exports(operation_id,payload) VALUES(?,?)", ("op", b"bytes"))
                db.rollback()
            self.assertEqual(DEMO["observe"](path, "op"), [])
            DEMO["run"](root, protected=True, operations=1)
            receipts = (root / "baseline-receipts.jsonl").read_bytes()
            agent = (root / "baseline-agent.jsonl").read_bytes()
            repeat = dict(json.loads(receipts), seq=6)
            output = audit(agent, receipts + json.dumps(repeat).encode())["outputs"][0]
            self.assertTrue(output["by_end"]["supported"])
            self.assertEqual(len(output["by_end"]["matching_effects"]), 1)
            self.assertEqual(len(output["by_end"]["matching_effects"][0]["evidence"]), 2)

    def test_commit_lost_reply_visible_to_separate_reader(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "db.sqlite"
            DEMO["create_store"](path, False)
            with self.assertRaises(DEMO["LostReply"]):
                DEMO["write_store"](path, "op", b"data", protected=False, lose_reply=True)
            self.assertEqual(DEMO["observe"](path, "op"), [(1, b"data")])

    def test_protected_conflicting_payload_is_rejected(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "db.sqlite"
            DEMO["create_store"](path, True)
            DEMO["write_store"](path, "op", b"original", protected=True)
            with self.assertRaises(DEMO["PayloadConflict"]):
                DEMO["write_store"](path, "op", b"changed", protected=True)
            self.assertEqual(DEMO["observe"](path, "op"), [(1, b"original")])

    def test_paired_runs_and_real_rows(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "experiment"
            command = [sys.executable, str(SCRIPT), str(path), "--operations", "5"]
            result = subprocess.run(command, check=True, capture_output=True, text=True)
            self.assertIn("protected=5 committed rows, naive=10 committed rows", result.stdout)
            for protected, prefix, label, expected in [
                (True, "baseline-", "protected", 1), (False, "", "naive", 2)
            ]:
                agent, receipts = [(path / (prefix + name)).read_bytes()
                                   for name in ("agent.jsonl", "receipts.jsonl")]
                report = audit(agent, receipts)
                self.assertEqual(report["has_findings"], not protected)
                self.assertEqual(len(report["outputs"]), 5)
                recorded = [json.loads(line) for line in receipts.splitlines()]
                for i in range(1, 6):
                    operation = f"export-{i}"
                    rows = DEMO["observe"](path / (label + ".sqlite"), operation)
                    self.assertEqual(len(rows), expected)
                    self.assertEqual({payload for _, payload in rows},
                                     {f"sample,value\nR{i},17\n".encode()})
                    self.assertEqual(
                        {(f"row:{rid}", digest_bytes(payload)) for rid, payload in rows},
                        {(r["effect_id"], r["digest"]) for r in recorded
                         if r["operation_id"] == operation},
                    )
                for output in report["outputs"]:
                    self.assertEqual(output["by_end"]["multiple_effect_ids"], not protected)
                    self.assertEqual([o["outcome"] for o in output["tool_outcomes"]],
                                     ["timeout", "api_completed"])
                    self.assertEqual(output["claims"][0]["at_claim"]["supported"], protected)
                self.assertEqual(build_bundle(agent, receipts)["report"], report)
            before = (path / "agent.jsonl").read_bytes()
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
            self.assertEqual((path / "agent.jsonl").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
