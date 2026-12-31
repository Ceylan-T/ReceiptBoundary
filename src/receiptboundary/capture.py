"""Thread-safe, in-process capture of separately reported agent and observer events.

This SDK orders submissions, not external effects. It has no authentication or
durability guarantee. Only the observer should report sink observations.
"""
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from .audit import InputError, _read


def digest_bytes(payload: bytes) -> str:
    """Return the audit contract digest of actual immutable bytes."""
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    return "sha256:" + sha256(payload).hexdigest()


class _Agent:
    def __init__(self, capture):
        self._capture = capture

    def intent(self, op, out, digest):
        return self._capture._record("intent", op, out, digest=digest)

    def tool(self, op, out, attempt_id, outcome):
        return self._capture._record("tool_outcome", op, out,
                                     attempt_id=attempt_id, outcome=outcome)

    def claim(self, op, out, digest):
        return self._capture._record("claim", op, out, digest=digest)


class _Observer:
    def __init__(self, capture):
        self._capture = capture

    def effect(self, op, out, effect_id, digest):
        return self._capture._record("effect", op, out, effect_id=effect_id,
                                    digest=digest)


class Capture:
    """One shared sequence for a single run in a single process.

    Capture order is the order in which calls commit under a lock. It is not
    wall-clock order, a remote store's commit order, or deterministic thread
    scheduling. Record at observation time, not retrospectively. The role
    objects reduce accidental misuse but are not a trust boundary.
    """

    def __init__(self, run_id: str):
        _read(json.dumps(dict(seq=1, kind="intent", run_id=run_id,
                              operation_id="_", output_id="_",
                              digest=digest_bytes(b""))).encode(), "agent")
        self._run_id = run_id
        self._lock = Lock()
        self._seq = 0
        self._intents = set()
        self._streams = {"agent": [], "receipt": []}
        self.agent = _Agent(self)
        self.observer = _Observer(self)

    def _record(self, kind, op, out, **fields):
        source = "receipt" if kind == "effect" else "agent"
        with self._lock:
            seq = self._seq + 1
            line = json.dumps(dict(seq=seq, kind=kind, run_id=self._run_id,
                                   operation_id=op, output_id=out, **fields),
                              separators=(",", ":"), allow_nan=False).encode()
            _read(line, source)
            key = (op, out)
            if kind == "intent":
                if key in self._intents:
                    raise InputError("duplicate intent identity")
                self._intents.add(key)
            elif kind != "effect" and key not in self._intents:
                raise InputError("agent event requires a preceding intent")
            self._streams[source].append(line + b"\n")
            self._seq = seq
            return seq

    def snapshot(self) -> tuple[bytes, bytes]:
        """Return an immutable, consistent (agent, receipt) pair."""
        with self._lock:
            return tuple(b"".join(self._streams[name])
                         for name in ("agent", "receipt"))

    def export(self, new_dir) -> tuple[Path, Path]:
        """Write a paired snapshot in a new directory; refuse collisions.

        This is an offline convenience export, not a crash-atomic journal.
        Incomplete exports after an I/O failure must not be used.
        """
        destination = Path(new_dir)
        snapshot = self.snapshot()
        destination.mkdir(mode=0o700)
        paths = (destination / "agent.jsonl", destination / "receipts.jsonl")
        created = []
        try:
            for path, data in zip(paths, snapshot):
                with path.open("xb") as stream:
                    created.append(path)
                    stream.write(data)
        except OSError:
            for path in created:
                path.unlink()
            destination.rmdir()
            raise
        return paths
