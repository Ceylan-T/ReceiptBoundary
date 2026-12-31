"""Test the local journal capability at Studio's real HTTP boundary."""
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from receiptboundary import audit
from receiptboundary.capture import digest_bytes
from receiptboundary.journal import DurableCapture
from receiptboundary.studio import Studio, _process


class JournalStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "private-journal.sqlite"
        self.capture = DurableCapture(self.path, "run")
        self.digest = digest_bytes(b"measurement")
        self.server = Studio(self.path)
        self.thread = Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def request(self, method="POST", body=None, *, path=None, **headers):
        if body is None and method == "POST":
            body = {"journal_refresh": True}
        default = {"Content-Type": "application/json", "Origin": self.server.origin}
        default.update(headers)
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request(method, path or self.server.route,
                               json.dumps(body).encode() if body is not None else None,
                               headers={k:v for k,v in default.items() if v is not None})
            response = connection.getresponse()
            data = response.read()
            if response.headers.get_content_type() == "application/json":
                data = json.loads(data)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            return response.status, data
        finally:
            connection.close()

    def test_explicit_refresh_only_and_no_paths(self):
        with patch("receiptboundary.journal.read_snapshot", side_effect=AssertionError):
            status, page = self.request("GET", Origin=None)
        self.assertEqual(status, 200)
        self.assertIn(b'"journal":{"snapshot":false}', page)
        self.assertNotIn(str(self.path).encode(), page)
        self.assertEqual(self.request(body={"journal_refresh":True,"path":"other.sqlite"})[0], 422)
        self.assertEqual(self.request(body={"journal_refresh":1})[0], 422)
        for headers in ({"Origin":None}, {"Origin":"https://example.org"},
                        {"Host":"example.org"}, {"path":"/?token=wrong"}):
            with patch("receiptboundary.journal.read_snapshot", side_effect=AssertionError):
                self.assertEqual(self.request(**headers)[0], 403)
        with self.assertRaisesRegex(ValueError, "No journal configured"):
            _process(b'{"journal_refresh":true}')

    def test_empty_then_each_committed_snapshot(self):
        self.assertEqual(self.request()[0], 422)
        self.capture.agent.intent("operation", "output", self.digest)
        self.capture.agent.tool("operation", "output", "attempt", "timeout")
        self.capture.agent.claim("operation", "output", self.digest)
        initial = sha256(self.path.read_bytes()).hexdigest()
        status, first = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(first["journal"], {"snapshot":True, "end_seq":3, "events":3})
        self.assertEqual(first["current"]["report"], audit(*self.capture.snapshot()))
        self.assertEqual(sha256(self.path.read_bytes()).hexdigest(), initial)
        self.assertTrue(first["current"]["report"]["has_findings"])
        self.capture.observer.effect("operation", "output", "effect", self.digest)
        status, second = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(second["journal"]["end_seq"], 4)
        self.assertEqual(second["current"]["report"], audit(*self.capture.snapshot()))
        self.assertNotEqual(first["current"]["report"]["input_sha256"], second["current"]["report"]["input_sha256"])
        self.assertEqual(self.request()[1], second)

    def test_replaced_path_rejected(self):
        self.path.rename(self.path.with_suffix(".old"))
        replacement = DurableCapture(self.path, "different-run")
        replacement.agent.intent("op", "out", self.digest)
        status, result = self.request()
        self.assertEqual(status, 422)
        self.assertIn("replaced", result["error"])

    def test_limit_failure_is_not_partial_report(self):
        self.capture.agent.intent("op", "out", self.digest)
        with patch("receiptboundary.studio.MAX_REPORT", 10):
            status, result = self.request()
        self.assertEqual(status, 422)
        self.assertEqual(set(result), {"error"})


if __name__ == "__main__":
    unittest.main()
