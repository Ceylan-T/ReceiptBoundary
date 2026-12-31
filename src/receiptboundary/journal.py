"""Durable local capture order in a SQLite journal, not external-effect truth."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys

from .audit import InputError, _read
from .capture import Capture, _Agent, _Observer, digest_bytes

MAX_EVENTS = 4096
MAX_BYTES = 16 * 1024 * 1024  # each exported stream
SCHEMA_VERSION = 1

_DDL = (
    "CREATE TABLE metadata (version INTEGER NOT NULL, run_id TEXT NOT NULL)",
    "CREATE TABLE events (seq INTEGER PRIMARY KEY, source TEXT NOT NULL,"
    "kind TEXT NOT NULL, op TEXT NOT NULL, output TEXT NOT NULL, line BLOB NOT NULL)",
    "CREATE UNIQUE INDEX once_intent ON events(op, output) WHERE kind='intent'",
    "CREATE TRIGGER no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append only'); END",
    "CREATE TRIGGER no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append only'); END",
)


def _validate_run(run):
    _read(json.dumps(dict(seq=1, kind="intent", run_id=run, operation_id="_",
                          output_id="_", digest=digest_bytes(b""))).encode(), "agent")


@contextmanager
def _connection(path, write=False):
    # Explicit rw/ro URI modes never recreate a missing file. SQLite performs
    # rollback-journal recovery when a writer reopens an interrupted database.
    db = None
    try:
        db = sqlite3.connect(Path(path).absolute().as_uri() +
                             ("?mode=rw" if write else "?mode=ro"),
                             timeout=5, isolation_level=None, uri=True)
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            db.execute("PRAGMA synchronous=FULL")
        else:
            db.execute("PRAGMA query_only=ON")
        yield db
    except sqlite3.Error as exc:
        raise InputError("journal SQLite operation failed: " + str(exc)) from exc
    finally:
        if db is not None:
            db.close()


def _metadata(db):
    rows = db.execute("SELECT version, CASE WHEN typeof(run_id)='text' AND "
                      "length(CAST(run_id AS BLOB)) <= ? THEN run_id END FROM metadata LIMIT 2",
                      (MAX_BYTES,)).fetchall()
    if len(rows) != 1 or rows[0][0] != SCHEMA_VERSION:
        raise InputError("unknown journal schema")
    run = rows[0][1]
    _validate_run(run)
    return run


def _inspect(db):
    """Read one bounded prefix; validate stored bytes and index fields."""
    run = _metadata(db)
    count, receipt_bytes, agent_bytes, invalid = db.execute(
        "SELECT count(*), coalesce(sum(CASE WHEN source='receipt' THEN length(line) ELSE 0 END),0),"
        "coalesce(sum(CASE WHEN source='agent' THEN length(line) ELSE 0 END),0), "
        "coalesce(sum(CASE WHEN source NOT IN ('agent','receipt') OR typeof(line)!='blob' OR length(line)>? THEN 1 ELSE 0 END),0) FROM events",
        (MAX_BYTES,)
    ).fetchone()
    if invalid or count > MAX_EVENTS or max(receipt_bytes, agent_bytes) > MAX_BYTES:
        raise InputError("journal snapshot exceeds event or byte limit")
    streams = {"agent": [], "receipt": []}
    intents = set()
    for seq, source, kind, op, output, line in db.execute(
            "SELECT seq,source,kind,op,output,line FROM events ORDER BY seq"):
        if seq != sum(map(len, streams.values())) + 1 or source not in streams:
            raise InputError("invalid stored sequence or source")
        if not isinstance(line, bytes) or len(line) > MAX_BYTES or not line.endswith(b"\n"):
            raise InputError("invalid stored line")
        events = _read(line, source)
        if len(events) != 1:
            raise InputError("invalid stored line event count")
        event = events[0]
        if (event.seq, event.kind, event.key) != (seq, kind, (run, op, output)):
            raise InputError("journal indexed fields disagree with stored event")
        if kind == "intent":
            if (op, output) in intents:
                raise InputError("duplicate stored intent identity")
            intents.add((op, output))
        elif kind != "effect" and (op, output) not in intents:
            raise InputError("stored agent event lacks preceding intent")
        streams[source].append(line)
    return run, tuple(b"".join(streams[s]) for s in ("agent", "receipt"))


def read_snapshot(path) -> tuple[bytes, bytes]:
    """Read an immutable committed prefix from an existing local journal."""
    with _connection(path) as db:
        db.execute("BEGIN")
        _, data = _inspect(db)
        db.execute("COMMIT")
        return data


class DurableCapture:
    """Local SQLite capture replacing in-memory Capture for one exact run.

    Initialize before launching producers. Each event obtains the write lock,
    validates and commits its globally assigned sequence. This is collector
    commit order, not external action time. No retries after uncertain commit.
    """

    def __init__(self, path, run_id):
        _validate_run(run_id)
        self.path = Path(path).absolute()
        self._run_id = run_id
        created = False
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
            created = True
        with _connection(self.path, write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            if created:
                for command in _DDL:
                    db.execute(command)
                db.execute("INSERT INTO metadata VALUES (?,?)",
                           (SCHEMA_VERSION, run_id))
            current, _ = _inspect(db)
            if current != run_id:
                raise InputError("journal run identity does not match")
            db.execute("COMMIT")
        self.agent = _Agent(self)
        self.observer = _Observer(self)

    def _record(self, kind, op, out, **fields):
        source = "receipt" if kind == "effect" else "agent"
        with _connection(self.path, write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            if _metadata(db) != self._run_id:
                raise InputError("journal run identity changed")
            count, end = db.execute("SELECT count(*),coalesce(max(seq),0) FROM events").fetchone()
            if count != end or count >= MAX_EVENTS:
                raise InputError("journal sequence invalid or event limit reached")
            seq = end + 1
            line = json.dumps(dict(seq=seq, kind=kind, run_id=self._run_id,
                                  operation_id=op, output_id=out, **fields),
                              separators=(",", ":"), allow_nan=False).encode() + b"\n"
            if len(line) > MAX_BYTES:
                raise InputError("event exceeds journal byte limit")
            _read(line, source)
            size = db.execute("SELECT coalesce(sum(length(line)),0) FROM events WHERE source=?",
                              (source,)).fetchone()[0]
            if size + len(line) > MAX_BYTES:
                raise InputError("journal stream byte limit reached")
            exists = db.execute("SELECT 1 FROM events WHERE kind='intent' AND op=? AND output=?",
                                (op, out)).fetchone() is not None
            if kind == "intent" and exists:
                raise InputError("duplicate intent identity")
            if kind not in ("intent", "effect") and not exists:
                raise InputError("agent event requires a preceding intent")
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)",
                       (seq, source, kind, op, out, line))
            db.execute("COMMIT")
            return seq

    def snapshot(self):
        with _connection(self.path) as db:
            db.execute("BEGIN")
            run, data = _inspect(db)
            if run != self._run_id:
                raise InputError("journal run identity changed")
            db.execute("COMMIT")
            return data

    export = Capture.export


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="initialize or verify an existing journal")
    init.add_argument("database", type=Path)
    init.add_argument("--run-id", required=True)
    export = commands.add_parser("export", help="copy one committed prefix to a new directory")
    export.add_argument("database", type=Path)
    export.add_argument("--output", type=Path, required=True)
    inspect = commands.add_parser("inspect", help="summarize one committed prefix")
    inspect.add_argument("database", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            DurableCapture(args.database, args.run_id)
        elif args.command == "export":
            class Snapshot:
                def snapshot(self):
                    return read_snapshot(args.database)
            Capture.export(Snapshot(), args.output)
        else:
            agent, observer = read_snapshot(args.database)
            print(json.dumps({"agent_events": len(agent.splitlines()),
                              "receipt_events": len(observer.splitlines()),
                              "scope": "collector_committed_prefix"}))
    except (InputError, OSError) as exc:
        print("receiptboundary-journal: " + str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
