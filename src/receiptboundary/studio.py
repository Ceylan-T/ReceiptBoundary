"""Local, in-memory replay workspace. Intended for one trusted desktop user."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import sys
from threading import Lock

from .audit import InputError, _unique
from .replay import build_bundle, demo_bundle, enrich, render

MAX_BODY = 8 * 1024 * 1024
MAX_REPORT = 32 * 1024 * 1024
POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)


def _process(body):
    """Only accept the content of exports. Never resolve paths supplied by a client."""
    obj = json.loads(body.decode("utf-8"), object_pairs_hook=_unique)
    if isinstance(obj, dict) and set(obj) == {"case"}:
        from .case import load
        if not isinstance(obj["case"], str):
            raise InputError("Expected case file contents.")
        return _encode(load(obj["case"].encode("utf-8")))
    pair = {"agent", "receipts"}
    both = pair | {"baseline_agent", "baseline_receipts"}
    if not isinstance(obj, dict) or (set(obj) - {"otel"}) not in (pair, both):
        raise InputError("Provide agent and receipts; include both baseline fields or neither.")
    if not all(isinstance(v, str) for v in obj.values()):
        raise InputError("Each export must be a JSONL string.")

    def load(prefix):
        try:
            return build_bundle(obj[prefix + "agent"].encode(), obj[prefix + "receipts"].encode())
        except InputError as error:
            label = "Baseline" if prefix else "Current"
            raise InputError(f"{label}: {error}") from error

    result = {"current": load(""), "baseline": load("baseline_") if both <= set(obj) else None}
    enrich(result, obj["otel"].encode() if "otel" in obj else None)
    return _encode(result)


def _encode(result):
    # Claim snapshots can repeat evidence. Bound expanded output as well as uploads.
    output = bytearray()
    for fragment in json.JSONEncoder(separators=(",", ":")).iterencode(result):
        output.extend(fragment.encode("ascii"))
        if len(output) > MAX_REPORT:
            raise InputError("Expanded report exceeds 32 MiB; use smaller exports.")
    return output


class _Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # The request path contains the session secret.
        pass

    def _reply(self, code, body, mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", POLICY)
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._reply(status, json.dumps({"error": message}).encode())

    def _authorized(self):
        origin = self.headers.get_all("Origin", [])
        if (self.headers.get_all("Host") != [self.server.authority]
                or (origin and origin != [self.server.origin])
                or (self.command == "POST" and not origin)
                or not secrets.compare_digest(self.path.encode(), self.server.route.encode())):
            self._error(403, "Use the session URL printed by receiptboundary-studio.")
            return False
        return True

    def do_GET(self):
        if self._authorized():
            self._reply(200, self.server.html, "text/html")

    def do_POST(self):
        if not self._authorized():
            return
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"
                or "Content-Encoding" in self.headers or "Transfer-Encoding" in self.headers):
            self._error(415, "Send uncompressed JSON with Content-Length.")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or len(lengths[0]) > 12
                or not lengths[0].isascii() or not lengths[0].isdigit()):
            self._error(400, "Expected a single decimal Content-Length.")
            return
        length = int(lengths[0])
        if length > MAX_BODY:
            self._error(413, "Combined JSON request exceeds 8 MiB.")
            return
        if not self.server.busy.acquire(blocking=False):
            self._error(503, "An import is already running.")
            return
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                self._error(400, "Incomplete upload.")
                return
            try:
                data = _process(body)
            except InputError as exc:
                self._error(422, str(exc)[:512])
                return
            except (ValueError, RecursionError):
                self._error(400, "Invalid UTF-8 JSON request.")
                return
            self._reply(200, data)
        finally:
            self.server.busy.release()


class Studio(ThreadingHTTPServer):
    def __init__(self):
        self.html = render(demo_bundle()).encode()
        self.busy = Lock()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.authority
        self.route = "/?token=" + secrets.token_urlsafe(32)


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        with Studio() as server:
            print(f"Open locally: {server.origin}{server.route}", flush=True)
            print("Keep this URL private. Stop with Ctrl+C.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, InputError) as exc:
        print(f"receiptboundary-studio: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
