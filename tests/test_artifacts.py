import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from unittest.mock import patch

from receiptboundary import InputError, audit, audit_artifacts
from receiptboundary.artifacts import _check_platform
from test_audit import event, export


def digest(data):
    return "sha256:" + sha256(data).hexdigest()


PAYLOAD = b"well,absorbance\nA1,0.42\n"
D = digest(PAYLOAD)
OTHER = b"wrong payload\n"
E = digest(OTHER)


def supported_platform():
    try:
        _check_platform()
    except InputError:
        return False
    return True


@unittest.skipUnless(supported_platform(), "POSIX descriptor-relative no-follow required")
class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.root = self.directory / "artifacts"
        self.root.mkdir()
        self.agent = self.directory / "agent.jsonl"
        self.receipt = self.directory / "receipt.jsonl"
        self.manifest = self.directory / "manifest.json"
        self.agent.write_bytes(export(event(1, "intent", digest=D), event(5, "claim", digest=D)))
        self.receipt.write_bytes(export(event(2, "effect", digest=D)))
        (self.root / "result.csv").write_bytes(PAYLOAD)

    def entry(self, **changes):
        entry = dict(run_id="run-1", operation_id="op-1", output_id="out.csv",
                     effect_id="e1", digest=D, path="result.csv")
        entry.update(changes)
        return entry

    def write_manifest(self, entries=None, **changes):
        obj = {"schema_version": 1, "agent_sha256": sha256(self.agent.read_bytes()).hexdigest(),
               "receipt_sha256": sha256(self.receipt.read_bytes()).hexdigest(),
               "entries": [self.entry()] if entries is None else entries}
        obj.update(changes)
        self.manifest.write_text(json.dumps(obj), encoding="utf-8")

    def run_audit(self):
        return audit_artifacts(self.agent, self.receipt, self.manifest, self.root)

    def cli(self, *extra, fmt="json"):
        return subprocess.run([sys.executable, "-m", "receiptboundary", "--agent", str(self.agent),
                               "--receipts", str(self.receipt), "--format", fmt, *extra],
                              capture_output=True, text=True, timeout=5)

    def flags(self):
        return ("--artifact-manifest", str(self.manifest), "--artifact-root", str(self.root))

    def entries(self, report):
        return report["artifact_verification"]["entries"]

    def test_matching_redelivery_and_reference(self):
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(6, "effect", digest=D)))
        self.write_manifest()
        before = audit(self.agent.read_bytes(), self.receipt.read_bytes())
        report = self.run_audit()
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["outputs"], before["outputs"])
        self.assertFalse(report["has_findings"])
        self.assertFalse(report["reconciliation_has_findings"])
        check = report["artifact_verification"]
        self.assertEqual(check["scope"], "audit_time_local_bytes_only")
        self.assertEqual(check["manifest_sha256"], sha256(self.manifest.read_bytes()).hexdigest())
        self.assertEqual(len(self.entries(report)), 1)
        row = self.entries(report)[0]
        self.assertEqual(row["observed_digest"], D)
        self.assertEqual(row["expected_digest"], D)
        self.assertEqual(row["bytes_read"], len(PAYLOAD))
        self.assertEqual(row["status"], "matching")
        self.assertEqual([r["seq"] for r in row["receipt_evidence"]], [2, 6])

    def test_mismatched_missing_unmapped(self):
        for status in ("mismatched", "missing", "unmapped"):
            with self.subTest(status=status):
                self.write_manifest([] if status == "unmapped" else [self.entry(path="missing/nested.csv")]
                                    if status == "missing" else [self.entry()])
                (self.root / "result.csv").write_bytes(OTHER)
                report = self.run_audit()
                row = self.entries(report)[0]
                self.assertEqual(row["status"], status)
                self.assertTrue(report["has_findings"])
                self.assertFalse(report["reconciliation_has_findings"])
                self.assertTrue(report["outputs"][0]["claims"][0]["at_claim"]["supported"])
                self.assertEqual(row["observed_digest"], E if status == "mismatched" else None)

    def test_matching_file_cannot_retroactively_support_claim(self):
        self.receipt.write_bytes(export(event(6, "effect", digest=D)))
        self.write_manifest()
        report = self.run_audit()
        self.assertEqual(self.entries(report)[0]["status"], "matching")
        self.assertFalse(report["artifact_verification"]["has_findings"])
        self.assertTrue(report["reconciliation_has_findings"])
        self.assertTrue(report["has_findings"])
        claim = report["outputs"][0]["claims"][0]
        self.assertFalse(claim["at_claim"]["supported"])
        self.assertTrue(claim["by_end"]["supported"])

    def test_conflicting_effect_identity_not_hashed(self):
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(6, "effect", digest=D, operation_id="other")))
        self.write_manifest()
        with patch("receiptboundary.artifacts._verify", side_effect=AssertionError("conflict must not be read")):
            report = self.run_audit()
        self.assertEqual([r["status"] for r in self.entries(report)], ["receipt_conflict", "receipt_conflict"])
        self.assertTrue(all(r["observed_digest"] is None for r in self.entries(report)))
        self.assertEqual(len(report["unmatched_receipts"]), 1)
        self.assertTrue(report["outputs"][0]["claims"][0]["at_claim"]["supported"])
        self.assertFalse(report["outputs"][0]["claims"][0]["by_end"]["supported"])

    def test_same_identity_conflicting_digest_not_hashed(self):
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(4, "effect", digest=E)))
        self.write_manifest()
        with patch("receiptboundary.artifacts._verify", side_effect=AssertionError("conflict must not be read")):
            report = self.run_audit()
        row = self.entries(report)[0]
        self.assertEqual(row["status"], "receipt_conflict")
        self.assertEqual(set(row["recorded_digests"]), {D, E})
        self.assertEqual(len(row["receipt_evidence"]), 2)

    def test_distinct_effects_not_collapsed_even_with_identical_digest(self):
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(4, "effect", digest=D, effect_id="e2")))
        (self.root / "other.csv").write_bytes(PAYLOAD)
        self.write_manifest([self.entry(), self.entry(effect_id="e2", path="other.csv")])
        report = self.run_audit()
        self.assertEqual([r["status"] for r in self.entries(report)], ["matching", "matching"])
        self.assertTrue(report["has_findings"])
        self.assertTrue(report["outputs"][0]["by_end"]["multiple_effect_ids"])

    def test_unmatched_receipt_bytes_match_without_supporting_intent(self):
        self.receipt.write_bytes(export(event(2, "effect", digest=D, run_id="other-run")))
        self.write_manifest([self.entry(run_id="other-run")])
        report = self.run_audit()
        self.assertEqual(self.entries(report)[0]["status"], "matching")
        self.assertEqual(len(report["unmatched_receipts"]), 1)
        self.assertTrue(report["has_findings"])
        self.assertFalse(report["outputs"][0]["by_end"]["supported"])

    def test_manifest_tampered_or_unknown_identity(self):
        for entry in (self.entry(run_id="another"), self.entry(operation_id="else"),
                      self.entry(output_id="another.csv"), self.entry(effect_id="ghost"),
                      self.entry(digest=E), self.entry(digest="bad"),
                      self.entry(unexpected=True), self.entry(effect_id=" ")):
            with self.subTest(entry=entry):
                self.write_manifest([entry])
                with patch("receiptboundary.artifacts._verify", side_effect=AssertionError("invalid manifest must not read payload")):
                    with self.assertRaises(InputError):
                        self.run_audit()

    def test_manifest_stale_and_strict_fields(self):
        for changes in ({"agent_sha256": "0" * 64}, {"receipt_sha256": "0" * 64},
                        {"schema_version": True}, {"schema_version": 2}, {"extra": 1},
                        {"entries": [1]}):
            with self.subTest(changes=changes):
                self.write_manifest(**changes)
                with self.assertRaises(InputError):
                    self.run_audit()
        self.write_manifest()
        x = self.manifest.read_text()
        for duplicate in (x.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'),
                          x.replace('"effect_id": "e1"', '"effect_id": "e1", "effect_id": "e1"')):
            self.manifest.write_text(duplicate)
            with self.assertRaises(InputError):
                self.run_audit()
        self.manifest.write_bytes(b"\xff")
        with self.assertRaises(InputError):
            self.run_audit()

    def test_duplicate_mappings_and_paths(self):
        self.write_manifest([self.entry(), self.entry(path="second.csv")])
        with self.assertRaises(InputError):
            self.run_audit()
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(4, "effect", digest=D, effect_id="e2")))
        self.write_manifest([self.entry(), self.entry(effect_id="e2")])
        with self.assertRaises(InputError):
            self.run_audit()

    def test_unsafe_relative_paths(self):
        for path in ("/etc/passwd", "../a", "./a", "a/../b", "a/./b", "a//b", "a/",
                     "", "C:/a", "C:drive-relative", "\\\\server\\share", "a\\b", "a.",
                     " a", "a ", "a/\x00b", "a/\x7fb", "a/\ud800", "a/" * 65 + "b"):
            with self.subTest(path=path):
                self.write_manifest([self.entry(path=path)])
                with self.assertRaises(InputError):
                    self.run_audit()

    def test_symlinks_final_intermediate_and_root(self):
        outside = self.directory / "outside"
        outside.mkdir()
        (outside / "payload.csv").write_bytes(PAYLOAD)
        (self.root / "link.csv").symlink_to(outside / "payload.csv")
        (self.root / "linkdir").symlink_to(outside, target_is_directory=True)
        for path in ("link.csv", "linkdir/payload.csv"):
            self.write_manifest([self.entry(path=path)])
            with self.assertRaises((InputError, OSError)):
                self.run_audit()
        alias = self.directory / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.root = alias
        self.write_manifest()
        with self.assertRaises((InputError, OSError)):
            self.run_audit()

    def test_nonregular_and_hardlinked_files(self):
        os.mkfifo(self.root / "fifo")
        (self.root / "dir").mkdir()
        os.link(self.root / "result.csv", self.root / "hardlink.csv")
        for path in ("fifo", "dir", "hardlink.csv", "result.csv"):
            self.write_manifest([self.entry(path=path)])
            with self.assertRaises(InputError):
                self.run_audit()

    def test_input_alias_cannot_be_artifact(self):
        self.root = self.directory
        for path in (self.agent.name, self.receipt.name, self.manifest.name):
            self.write_manifest([self.entry(path=path)])
            with self.assertRaisesRegex(InputError, "input export or manifest"):
                self.run_audit()
        self.manifest = self.agent
        with self.assertRaisesRegex(InputError, "separate files"):
            self.run_audit()

    def test_payload_limits(self):
        self.write_manifest()
        with patch("receiptboundary.artifacts.MAX_ARTIFACT_BYTES", len(PAYLOAD)-1):
            with self.assertRaisesRegex(InputError, "byte limit"):
                self.run_audit()
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(4, "effect", digest=D, effect_id="e2")))
        (self.root / "second.csv").write_bytes(PAYLOAD)
        self.write_manifest([self.entry(), self.entry(effect_id="e2", path="second.csv")])
        with patch("receiptboundary.artifacts.MAX_TOTAL_ARTIFACT_BYTES", 2*len(PAYLOAD)-1):
            with self.assertRaisesRegex(InputError, "byte limit"):
                self.run_audit()
        with patch("receiptboundary.artifacts.MAX_MANIFEST_BYTES", 1):
            with self.assertRaisesRegex(InputError, "byte limit"):
                self.run_audit()
        with patch("receiptboundary.artifacts.MAX_EXPORT_BYTES", 1):
            with self.assertRaisesRegex(InputError, "byte limit"):
                self.run_audit()

    def test_path_replaced_after_read_is_invalid(self):
        from receiptboundary.artifacts import _bounded_read
        self.write_manifest()

        def replace_after_read(fd, info, limit, *, collect):
            result = _bounded_read(fd, info, limit, collect=collect)
            if not collect:
                (self.root / "result.csv").rename(self.root / "previous.csv")
                (self.root / "result.csv").write_bytes(PAYLOAD)
            return result

        with patch("receiptboundary.artifacts._bounded_read", side_effect=replace_after_read):
            with self.assertRaisesRegex(InputError, "path changed"):
                self.run_audit()

    def test_directory_replaced_after_read_is_invalid(self):
        from receiptboundary.artifacts import _bounded_read
        (self.root / "nested").mkdir()
        (self.root / "nested" / "result.csv").write_bytes(PAYLOAD)
        self.write_manifest([self.entry(path="nested/result.csv")])

        def replace_after_read(fd, info, limit, *, collect):
            result = _bounded_read(fd, info, limit, collect=collect)
            if not collect:
                (self.root / "nested").rename(self.root / "previous")
                (self.root / "nested").mkdir()
                (self.root / "nested" / "result.csv").write_bytes(PAYLOAD)
            return result

        with patch("receiptboundary.artifacts._bounded_read", side_effect=replace_after_read):
            with self.assertRaisesRegex(InputError, "directory path changed"):
                self.run_audit()

    def test_cli_contract_v1_v2(self):
        self.write_manifest()
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), audit(self.agent.read_bytes(), self.receipt.read_bytes()))
        result = self.cli(*self.flags())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), self.run_audit())
        (self.root / "result.csv").write_bytes(OTHER)
        result = self.cli(*self.flags(), fmt="text")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("audit-time local bytes only", result.stdout)
        self.assertIn("mismatched", result.stdout)
        for flags in (self.flags()[:2], self.flags()[2:]):
            result = self.cli(*flags)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
        self.write_manifest([self.entry(path="../unsafe")])
        result = self.cli(*self.flags())
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unsafe", result.stderr)

    def test_binary_bytes_and_unmapped_files_never_read(self):
        payload = bytes(range(256)) + b"\x00\xff"
        digest_value = digest(payload)
        self.agent.write_bytes(export(event(1, "intent", digest=digest_value), event(5, "claim", digest=digest_value)))
        self.receipt.write_bytes(export(event(2, "effect", digest=digest_value)))
        (self.root / "result.csv").write_bytes(payload)
        os.mkfifo(self.root / "unrelated-fifo")
        (self.root / "unrelated-link").symlink_to(self.agent)
        self.write_manifest([self.entry(digest=digest_value)])
        result = self.run_audit()
        self.assertEqual(self.entries(result)[0]["status"], "matching")
        self.assertEqual(self.entries(result)[0]["observed_digest"], digest_value)
        self.assertEqual(self.entries(result)[0]["bytes_read"], len(payload))

    def test_effect_id_reused_across_outputs_is_conflict(self):
        self.agent.write_bytes(export(event(1, "intent", digest=D), event(3, "intent", digest=D, output_id="other")))
        self.receipt.write_bytes(export(event(2, "effect", digest=D), event(4, "effect", digest=D, output_id="other")))
        self.write_manifest([self.entry()])
        result = self.run_audit()
        self.assertEqual([row["status"] for row in self.entries(result)], ["receipt_conflict", "receipt_conflict"])
        self.assertTrue(result["has_findings"])

    def test_manifest_limit_and_symlink_input_ancestor(self):
        self.write_manifest()
        with patch("receiptboundary.artifacts.MAX_ENTRIES", 0):
            with self.assertRaises(InputError):
                self.run_audit()
        alias = self.directory / "input-alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        self.manifest = alias / self.manifest.name
        with self.assertRaises((InputError, OSError)):
            self.run_audit()

    def test_unsupported_platform_fails_closed(self):
        self.write_manifest()
        with patch("os.supports_dir_fd", set()):
            with self.assertRaisesRegex(InputError, "POSIX"):
                self.run_audit()
