from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from receiptboundary import audit, InputError
from receiptboundary.capture import Capture, digest_bytes
from receiptboundary.replay import build_bundle


DIGEST = digest_bytes(b"hello")


class CaptureTests(unittest.TestCase):
    def test_invalid_does_not_advance(self):
        with self.assertRaises(InputError):
            Capture("")
        c = Capture("run")
        with self.assertRaises(InputError):
            c.agent.claim("op", "out", DIGEST)
        self.assertEqual(c.agent.intent("op", "out", DIGEST), 1)
        with self.assertRaises(InputError):
            c.agent.intent("op", "out", DIGEST)
        with self.assertRaises(InputError):
            c.agent.tool("op", "out", "attempt", "made-up")
        with self.assertRaises(InputError):
            c.observer.effect("op", "out", "effect", "not-a-digest")
        self.assertEqual(c.agent.claim("op", "out", DIGEST), 2)
        self.assertEqual(c.observer.effect("op", "out", "effect", DIGEST), 3)
        r = audit(*c.snapshot())["outputs"][0]["claims"][0]
        self.assertFalse(r["at_claim"]["supported"])
        self.assertTrue(r["by_end"]["supported"])

    def test_thread_safe(self):
        c = Capture("run")
        def observe(i):
            out = f"file-{i}"
            c.agent.intent("op", out, DIGEST)
            c.observer.effect("op", out, f"saved-{i}", DIGEST)
            c.agent.claim("op", out, DIGEST)
            a, r = c.snapshot()
            rows = [json.loads(x) for x in (a + r).splitlines()]
            self.assertEqual(sorted(x["seq"] for x in rows),
                             list(range(1, len(rows) + 1)))
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(observe, range(100)))
        self.assertFalse(audit(*c.snapshot())["has_findings"])

    def test_duplicate_redelivery_vs_retry(self):
        c = Capture("run")
        c.agent.intent("op", "out", DIGEST)
        c.agent.tool("op", "out", "first", "timeout")
        c.observer.effect("op", "out", "effect", DIGEST)
        c.observer.effect("op", "out", "effect", DIGEST)
        c.agent.claim("op", "out", DIGEST)
        snapshot = c.snapshot()
        self.assertFalse(audit(*snapshot)["has_findings"])
        c.agent.tool("op", "out", "second", "api_completed")
        c.observer.effect("op", "out", "different", DIGEST)
        self.assertTrue(audit(*c.snapshot())["has_findings"])
        self.assertFalse(audit(*snapshot)["has_findings"])

    def test_orphan_and_pre_intent_allowed(self):
        c = Capture("run")
        c.observer.effect("op", "out", "effect", DIGEST)
        c.observer.effect("op", "orphan", "other", DIGEST)
        c.agent.intent("op", "out", DIGEST)
        self.assertTrue(audit(*c.snapshot())["has_findings"])
        self.assertEqual(len(audit(*c.snapshot())["unmatched_receipts"]), 1)

    def test_export_and_replay(self):
        c = Capture("run")
        c.agent.intent("op", "report", DIGEST)
        with TemporaryDirectory() as t:
            dest = Path(t) / "export"
            paths = c.export(dest)
            self.assertEqual(tuple(p.read_bytes() for p in paths), c.snapshot())
            with self.assertRaises(FileExistsError):
                c.export(dest)
            self.assertTrue(build_bundle(*c.snapshot())["report"]["has_findings"])
