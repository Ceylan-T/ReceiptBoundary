"""Exercise the actual loopback HTTP interface without any external services."""
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import patch

from receiptboundary import audit
from receiptboundary.studio import MAX_BODY, Studio


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
AGENT = (EXAMPLES / "agent.jsonl").read_bytes()
RECEIPTS = (EXAMPLES / "receipts.jsonl").read_bytes()
PAIR = {"agent": AGENT.decode(), "receipts": RECEIPTS.decode()}


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Studio()
        cls.addClassCleanup(cls.server.server_close)
        thread = Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, method="POST", body=PAIR, path=None, **headers):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        default = {"Content-Type": "application/json", "Origin": self.server.origin}
        default.update(headers)
        try:
            payload = json.dumps(body).encode() if isinstance(body, dict) else body
            connection.request(method, path or self.server.route, payload,
                               headers={k: v for k, v in default.items() if v is not None})
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            if response.headers.get_content_type() == "application/json":
                data = json.loads(data)
            return response.status, data
        finally:
            connection.close()

    def test_only_loopback_and_demo(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, page = self.request("GET", None, Origin=None)
        self.assertEqual(status, 200)
        self.assertIn(b'"current"', page)
        self.assertNotIn(b"__BUNDLE__", page)
        self.assertNotIn(self.server.route.encode(), page)

    def test_reject_unknown_route_and_other_origins(self):
        for headers in ({"Origin": None}, {"Origin": "null"}, {"Origin": "https://example.org"},
                        {"Host": "example.org"}, {"path": "/?token=wrong"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(**headers)[0], 403)
        self.assertEqual(self.request("GET", None, path="/")[0], 403)

    def test_single_import_matches_audit(self):
        status, data = self.request()
        self.assertEqual(status, 200)
        self.assertIsNone(data["baseline"])
        self.assertEqual(data["current"]["report"], audit(AGENT, RECEIPTS))
        self.assertEqual([e["seq"] for e in data["current"]["events"]], [1, 2, 3, 5])

    def test_import_slot_released_before_response(self):
        from receiptboundary.studio import _Handler

        original = _Handler._reply
        held = []

        def observe(handler, *args, **kwargs):
            held.append(handler.server.busy.locked())
            return original(handler, *args, **kwargs)

        with patch.object(_Handler, "_reply", observe):
            self.assertEqual(self.request()[0], 200)
            self.assertEqual(self.request(body=b"not JSON")[0], 400)
            self.assertEqual(self.request(body={})[0], 422)
        self.assertEqual(held, [False, False, False])

    def test_two_runs_independent(self):
        status, data = self.request(body=dict(PAIR, baseline_agent=PAIR["agent"], baseline_receipts=""))
        self.assertEqual(status, 200)
        self.assertEqual(data["baseline"]["report"], audit(AGENT, b""))
        self.assertEqual(data["current"]["report"], audit(AGENT, RECEIPTS))

    def test_invalid_input_never_returns_partial_result(self):
        for bad in (dict(PAIR, baseline_agent=""), dict(PAIR, agent=None),
                    dict(PAIR, artifact_root="."), dict(PAIR, agent="examples/agent.jsonl"),
                    dict(PAIR, baseline_agent="bad", baseline_receipts=""),
                    b'{"agent":"a","agent":"b","receipts":""}'):
            with self.subTest(bad=bad):
                status, data = self.request(body=bad)
                self.assertEqual(status, 422)
                self.assertEqual(set(data), {"error"})
        self.assertEqual(self.request(body=b"\xff")[0], 400)

    def test_fresh_demo_after_upload(self):
        # Requests don't persist uploaded rows into another tab's initial state.
        saved = self.request("GET", None, Origin=None)
        marker = "unique-upload-marker"
        status, data = self.request(body=dict(PAIR, agent=PAIR["agent"].replace("demo-1", marker)))
        self.assertEqual(status, 200)
        self.assertEqual(data["current"]["events"][0]["run_id"], marker)
        self.assertEqual(saved, self.request("GET", None, Origin=None))

    def test_preserve_unicode_and_line_endings(self):
        data = {k: v.replace("demo-1", "测量").replace("\n", "\r\n") for k, v in PAIR.items()}
        status, response = self.request(body=data)
        self.assertEqual(status, 200)
        expected = audit(data["agent"].encode(), data["receipts"].encode())
        self.assertEqual(response["current"]["report"], expected)

    def test_content_and_size_bounds(self):
        self.assertEqual(self.request(**{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request(**{"Content-Length": str(MAX_BODY + 1)})[0], 413)
        self.assertEqual(self.request(**{"Content-Length": "-1"})[0], 400)
        with patch("receiptboundary.studio.MAX_REPORT", 10):
            self.assertEqual(self.request()[0], 422)
        with self.server.busy:
            self.assertEqual(self.request()[0], 503)
        self.assertEqual(self.request()[0], 200)
