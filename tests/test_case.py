"""Round-trip, reject tampering and exercise the case CLI."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from receiptboundary import case
from receiptboundary.audit import InputError
from receiptboundary.replay import build_bundle, enrich


DEMO = Path(__file__).resolve().parents[1] / "src" / "receiptboundary" / "demo"
A = (DEMO / "agent.jsonl").read_bytes()
R = (DEMO / "receipts.jsonl").read_bytes()
BA = (DEMO / "baseline-agent.jsonl").read_bytes()
BR = (DEMO / "baseline-receipts.jsonl").read_bytes()
OTEL = (DEMO / "traces.json").read_bytes()


class CaseTests(unittest.TestCase):
    def test_exact_round_trip(self):
        # Source formatting contributes to the audit hashes and line references.
        a = b"\r\n" + A.replace(b"\n", b"\r\n")
        r = b"\n" + R
        raw = case.pack(a, r, BA, BR, OTEL)
        loaded = case.load(raw)
        expected = enrich({"current": build_bundle(a, r), "baseline": build_bundle(BA, BR)}, OTEL)
        self.assertEqual(expected, loaded)
        self.assertEqual(loaded["current"]["report"]["input_sha256"]["agent"],
                         hashlib.sha256(a).hexdigest())
        self.assertNotIn(b'"report":', raw)

    def test_empty_receipts(self):
        loaded = case.load(case.pack(A, b""))
        self.assertIsNone(loaded["baseline"])
        self.assertTrue(loaded["current"]["report"]["has_findings"])

    def test_non_ascii_identifier(self):
        a = A.replace(b"results.csv", "雪.csv".encode())
        r = R.replace(b"results.csv", "雪.csv".encode())
        expected = build_bundle(a, r)
        restored = case.load(case.pack(a, r))["current"]
        self.assertEqual(expected["events"], restored["events"])
        self.assertEqual(expected["report"], restored["report"])

    def test_tamper_and_schema(self):
        good = json.loads(case.pack(A, R, BA, BR, OTEL))
        mutations = [
            lambda x: x.update(schema_version=True),
            lambda x: x.update(schema_version=2),
            lambda x: x.update(report={}),
            lambda x: x["current"].update(path="/etc/passwd"),
            lambda x: x["current"]["agent"].update(sha256="f"*64),
            lambda x: x["baseline"]["receipts"].update(sha256="0"*64),
            lambda x: x["otel"].update(byte_length=True),
            lambda x: x["current"]["agent"].update(encoding="hex"),
            lambda x: x["current"]["receipts"].update(data="!"),
            lambda x: x["current"]["agent"].update(byte_length=-1),
            lambda x: x["current"]["agent"].update(byte_length=case.MAX_EXPORT_BYTES+1),
            lambda x: x["baseline"].pop("agent"),
        ]
        for mutate in mutations:
            item = copy.deepcopy(good)
            mutate(item)
            with self.subTest(item=list(item)), self.assertRaises(InputError):
                case.load(json.dumps(item).encode())

    def test_duplicate_keys_and_invalid_json(self):
        raw = case.pack(A, R)
        for invalid in (b"", b"null", b"[]", b"\xff", b"\xef\xbb\xbf"+raw,
                        b'{"schema_version":1,'+raw[1:], b'{"bad":NaN}'):
            with self.subTest(invalid=invalid[:40]), self.assertRaises(InputError):
                case.load(invalid)

    def test_noncanonical_pad_bits(self):
        # A forged blob with valid SHA and length, but noncanonical pad bits.
        data = case._blob(b"a")
        self.assertEqual(data["data"], "YQ==")
        data["data"] = "YR=="
        with self.assertRaisesRegex(InputError, "noncanonical"):
            case._decode(data)

    def test_reaudit_forged_but_hash_valid(self):
        obj = json.loads(case.pack(A, R))
        obj["current"]["agent"] = case._blob(b'{"not":"an event"}')
        obj["binding_sha256"] = case._binding(b'{"not":"an event"}', R, None, None, None)
        with self.assertRaises(InputError):
            case.load(json.dumps(obj).encode())

    def test_reject_swapped_or_truncated_members_before_audit(self):
        raw = case.pack(A, R, BA, BR)
        for swap in (True, False):
            obj = json.loads(raw)
            if swap:
                c, b = obj["current"], obj["baseline"]
                c["receipts"], b["receipts"] = b["receipts"], c["receipts"]
            else:
                obj["current"]["receipts"] = case._blob(b"".join(R.splitlines(True)[:-1]))
            with patch.object(case, "_pair") as audit, self.assertRaisesRegex(InputError, "binding"):
                case.load(json.dumps(obj).encode())
            audit.assert_not_called()

    def test_bounds_and_missing_pair(self):
        with self.assertRaises(InputError):
            case.pack(A, R, BA)
        with self.assertRaises(InputError):
            case.pack("not bytes", R)
        raw = case.pack(A, R)
        with patch.object(case, "MAX_CASE_BYTES", len(raw)-1), self.assertRaises(InputError):
            case.load(raw)
        with patch.object(case, "MAX_EXPORT_BYTES", 1), self.assertRaises(InputError):
            case.pack(A, R)

    def test_cli_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            case_path = Path(directory)/"capture.rbcase.json"
            html = Path(directory)/"replay.html"
            def run(*args):
                return subprocess.run([sys.executable, "-m", "receiptboundary.case", *map(str, args)],
                                      capture_output=True, timeout=15)
            args = ("pack", "--agent", DEMO/"agent.jsonl", "--receipts", DEMO/"receipts.jsonl",
                    "--baseline-agent", DEMO/"baseline-agent.jsonl", "--baseline-receipts",
                    DEMO/"baseline-receipts.jsonl", "--otel", DEMO/"traces.json", "--output", case_path)
            result = run(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            orig = case_path.read_bytes()
            self.assertEqual(run(*args).returncode, 2)
            self.assertEqual(case_path.read_bytes(), orig)
            result = run("open", case_path, "--output", html)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("ReceiptBoundary", html.read_text(encoding="utf-8"))
            before = html.read_bytes()
            self.assertEqual(run("open", case_path, "--output", html).returncode, 2)
            self.assertEqual(html.read_bytes(), before)
            bad = Path(directory)/"invalid.rbcase.json"
            bad.write_bytes(b"{}")
            absent = Path(directory)/"absent.html"
            self.assertEqual(run("open", bad, "--output", absent).returncode, 2)
            self.assertFalse(absent.exists())
