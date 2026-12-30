import json
import random
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from receiptboundary import audit, InputError

D = "sha256:" + "a" * 64
E = "sha256:" + "b" * 64


def event(seq, kind, **changes):
    row = dict(seq=seq, kind=kind, run_id="run-1", operation_id="op-1", output_id="out.csv")
    if kind in ("intent", "claim", "effect"):
        row["digest"] = D
    if kind == "effect":
        row["effect_id"] = "e1"
    if kind == "tool_outcome":
        row.update(attempt_id="attempt-1", outcome="tool_error")
    row.update(changes)
    return row


def export(*events):
    return "".join(json.dumps(e) + "\n" for e in sorted(events, key=lambda e: e["seq"])).encode()


def check(receipts=(), *, tool="tool_error", digest=D):
    return audit(export(event(1, "intent"), event(3, "tool_outcome", outcome=tool),
                        event(5, "claim", digest=digest)), export(*receipts))


def statuses(report):
    claim = report["outputs"][0]["claims"][0]
    return claim["at_claim"]["supported"], claim["by_end"]["supported"]


class ReceiptTests(unittest.TestCase):
    def test_missing(self):
        r = check()
        self.assertEqual(statuses(r), (False, False))
        self.assertEqual(r["outputs"][0]["tool_outcomes"][0]["outcome"], "tool_error")
        self.assertTrue(r["has_findings"])

    def test_error_after_commit(self):
        r = check([event(2, "effect")])
        self.assertEqual(statuses(r), (True, True))
        self.assertEqual(r["outputs"][0]["tool_outcomes"][0]["outcome"], "tool_error")
        self.assertFalse(r["has_findings"])

    def test_late_after_error(self):
        r = check([event(6, "effect")])
        self.assertEqual(statuses(r), (False, True))
        self.assertEqual(r["outputs"][0]["tool_outcomes"][0]["outcome"], "tool_error")
        self.assertTrue(r["has_findings"])

    def test_transport_ack_not_proof(self):
        self.assertEqual(statuses(check(tool="transport_ack")), (False, False))

    def test_api_completed_not_proof(self):
        self.assertEqual(statuses(check([event(6, "effect")], tool="api_completed")), (False, True))

    def test_tool_result_not_proof(self):
        self.assertEqual(statuses(check(tool="tool_result")), (False, False))

    def test_timeout_does_not_erase_effect(self):
        self.assertEqual(statuses(check([event(2, "effect")], tool="timeout")), (True, True))

    def test_unavailable_does_not_erase_effect(self):
        self.assertEqual(statuses(check([event(2, "effect")], tool="unavailable")), (True, True))

    def test_another_run(self):
        r = check([event(2, "effect", run_id="old-replay")], tool="action_succeeded")
        self.assertEqual(statuses(r), (False, False))
        self.assertEqual(len(r["unmatched_receipts"]), 1)

    def test_another_operation(self):
        self.assertEqual(statuses(check([event(2, "effect", operation_id="op-2")])), (False, False))

    def test_another_output(self):
        self.assertEqual(statuses(check([event(2, "effect", output_id="other.csv")])), (False, False))

    def test_wrong_digest(self):
        self.assertEqual(statuses(check([event(2, "effect", digest=E)])), (False, False))

    def test_claim_wrong_digest(self):
        self.assertEqual(statuses(check([event(2, "effect", digest=E)], digest=E)), (False, False))

    def test_redelivery(self):
        r = check([event(2, "effect"), event(4, "effect"), event(6, "effect")])
        self.assertEqual(statuses(r), (True, True))
        self.assertFalse(r["has_findings"])
        evidence = r["outputs"][0]["by_end"]["matching_effects"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual([e["seq"] for e in evidence[0]["evidence"]], [2, 4, 6])

    def test_duplicate_distinct_effect_before_claim(self):
        r = check([event(2, "effect"), event(4, "effect", effect_id="e2")])
        self.assertEqual(statuses(r), (False, False))
        self.assertTrue(r["outputs"][0]["by_end"]["multiple_effect_ids"])

    def test_duplicate_distinct_effect_after_claim(self):
        self.assertEqual(statuses(check([event(2, "effect"), event(6, "effect", effect_id="e2")])), (True, False))

    def test_wrong_digest_second_effect(self):
        self.assertEqual(statuses(check([event(2, "effect"), event(6, "effect", effect_id="e2", digest=E)])), (True, False))

    def test_conflicting_effect_id_after_claim(self):
        r = check([event(2, "effect"), event(6, "effect", operation_id="different")])
        self.assertEqual(statuses(r), (True, False))
        self.assertTrue(r["outputs"][0]["by_end"]["conflicts"])

    def test_conflicting_digest_same_effect_id(self):
        self.assertEqual(statuses(check([event(2, "effect"), event(4, "effect", digest=E)])), (False, False))

    def test_receipt_before_intent(self):
        r = audit(export(event(2, "intent"), event(4, "claim")), export(event(1, "effect")))
        self.assertEqual(statuses(r), (False, False))
        self.assertTrue(r["outputs"][0]["by_end"]["pre_intent_receipts"])

    def test_two_outputs_not_interchangeable(self):
        agent = export(event(1, "intent"), event(2, "intent", output_id="B"),
                       event(5, "claim"), event(6, "claim", output_id="B"))
        r = audit(agent, export(event(3, "effect")))
        self.assertTrue(r["outputs"][0]["claims"][0]["at_claim"]["supported"])
        self.assertFalse(r["outputs"][1]["claims"][0]["at_claim"]["supported"])

    def test_intent_without_claim(self):
        r = audit(export(event(1, "intent")), b"")
        self.assertTrue(r["has_findings"])
        self.assertEqual(r["outputs"][0]["claims"], [])

    def test_multiple_claim_boundaries(self):
        r = audit(export(event(1, "intent"), event(2, "claim"), event(4, "claim")), export(event(3, "effect")))
        self.assertEqual([c["at_claim"]["supported"] for c in r["outputs"][0]["claims"]], [False, True])

    def test_two_attempts_not_two_effects(self):
        r = audit(export(event(1, "intent"), event(2, "tool_outcome", outcome="timeout"),
                         event(4, "tool_outcome", attempt_id="attempt-2", outcome="tool_result"), event(5, "claim")),
                  export(event(3, "effect"), event(6, "effect")))
        self.assertEqual(statuses(r), (True, True))
        self.assertEqual(len(r["outputs"][0]["tool_outcomes"]), 2)

    def test_source_hash_and_physical_line_refs(self):
        a = export(event(1, "intent"), event(3, "claim"))
        b = b"\n" + export(event(2, "effect"))
        r = audit(a, b)
        self.assertEqual(r["input_sha256"], {"agent": sha256(a).hexdigest(), "receipt": sha256(b).hexdigest()})
        self.assertEqual(r["outputs"][0]["by_end"]["matching_effects"][0]["evidence"][0], {"source": "receipt", "line": 2, "seq": 2})

    def test_random_evidence_oracle(self):
        rng = random.Random(171)
        for _ in range(500):
            # Independent tiny set oracle: one intended key, no prior receipts.
            rows = [event(seq, "effect", effect_id=rng.choice("ab"),
                          digest=rng.choice([D, E]), operation_id=rng.choice(["op-1", "op-2"]))
                    for seq in (2, 4, 6, 7) if rng.random() < .7]
            expected = []
            for bound in (5, 7):
                histories = {(e["effect_id"], e["operation_id"], e["digest"])
                             for e in rows if e["seq"] <= bound}
                own = {(eid, digest) for eid, op, digest in histories if op == "op-1"}
                expected.append(len(own) == 1 and next(iter(own))[1] == D
                                and sum(eid == next(iter(own))[0] for eid, _, _ in histories) == 1)
            self.assertEqual(statuses(check(rows)), tuple(expected), rows)


class InputTests(unittest.TestCase):
    def test_bad_inputs(self):
        valid = export(event(1, "intent"))
        missing = event(2, "effect"); del missing["operation_id"]
        for a, b in [
            (b"", b""), (b"not-json", b""), (b"\xff", b""),
            (b'{"kind":"intent","kind":"claim"}\n', b""),
            (valid, export(missing)), (valid, export(event(1, "effect"))),
            (valid, export(event(2, "effect", digest="abc"))),
            (valid, export(event(2, "effect", effect_id=" "))),
            (valid, export(event(2, "effect", extra="x"))),
            (valid, export(event(2, "tool_outcome"))),
            (valid + export(event(2, "effect")), b""),
            (valid + export(event(2, "intent")), b""),
            (valid + export(event(2, "claim", operation_id="unknown")), b""),
            (export(event(True, "intent")), b""),
            (valid + export(event(2, "tool_outcome", outcome="magic")), b""),
            (valid + export(event(2, "claim")) + export(event(1, "claim")), b""),
        ]:
            with self.subTest(agent=a, receipt=b):
                with self.assertRaises(InputError):
                    audit(a, b)


class CLITests(unittest.TestCase):
    def run_cli(self, a, b, fmt="json", same=False):
        with tempfile.TemporaryDirectory() as d:
            first, second = Path(d)/"a", Path(d)/"b"
            first.write_bytes(a); second.write_bytes(b)
            return subprocess.run([sys.executable, "-m", "receiptboundary", "--agent", str(first),
                                   "--receipts", str(first if same else second), "--format", fmt],
                                  capture_output=True, text=True)

    def test_exit_zero(self):
        result = self.run_cli(export(event(1, "intent"), event(3, "claim")), export(event(2, "effect")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["has_findings"])

    def test_exit_one(self):
        result = self.run_cli(export(event(1, "intent"), event(3, "claim")), export(event(4, "effect")), "text")
        self.assertEqual(result.returncode, 1)
        self.assertIn("at claim=not confirmed", result.stdout)
        self.assertIn("by end=supported", result.stdout)

    def test_exit_two(self):
        result = self.run_cli(b"", b"")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("at least one intent", result.stderr)

    def test_same_file_rejected(self):
        result = self.run_cli(export(event(1, "intent")), b"", same=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
