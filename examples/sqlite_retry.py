"""Compare naive vs idempotent retry after a simulated lost SQLite commit reply.

Usage: python examples/sqlite_retry.py NEW_DIRECTORY [--operations N]

No remote systems, real payments or external AI are used. SQL transactions and
independent committed-byte reads are real; the lost reply is deliberately
injected after commit. The observer is a fresh SQLite connection, not an
independently authenticated service.
"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from receiptboundary.capture import Capture, digest_bytes


class LostReply(RuntimeError):
    """Injected only after the writer has committed and closed."""


class PayloadConflict(ValueError):
    """An existing idempotency key was reused with different payload bytes."""


def create_store(db, protected):
    uniqueness = ", UNIQUE(operation_id)" if protected else ""
    with closing(sqlite3.connect(db)) as writer, writer:
        writer.execute(
            "CREATE TABLE exports (id INTEGER PRIMARY KEY, "
            "operation_id TEXT NOT NULL, payload BLOB NOT NULL" + uniqueness + ")"
        )


def write_store(db, operation_id, payload, *, protected, lose_reply=False):
    """Persist one export; reject changed bytes on protected-key collision."""
    with closing(sqlite3.connect(db)) as writer, writer:
        if protected:
            writer.execute(
                "INSERT INTO exports(operation_id, payload) VALUES(?, ?) "
                "ON CONFLICT(operation_id) DO NOTHING", (operation_id, payload)
            )
            row = writer.execute(
                "SELECT payload FROM exports WHERE operation_id = ?", (operation_id,)
            ).fetchone()
            if row is None or row[0] != payload:
                raise PayloadConflict("idempotency key reused with different bytes")
        else:
            writer.execute("INSERT INTO exports(operation_id, payload) VALUES(?, ?)",
                           (operation_id, payload))
    # Leaving the transaction context commits and leaving closing() closes.
    if lose_reply:
        raise LostReply("simulated transport failure after commit")


def observe(db, operation_id):
    """Read exact committed bytes through a separate read-only connection."""
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
        return reader.execute(
            "SELECT id, payload FROM exports WHERE operation_id = ? ORDER BY id",
            (operation_id,)
        ).fetchall()


def run(root, *, protected, operations):
    label = "protected" if protected else "naive"
    db = root / (label + ".sqlite")
    create_store(db, protected)
    capture = Capture(label)
    rows = 0
    for i in range(operations):
        operation = f"export-{i + 1}"
        output = "report.csv"
        content = f"sample,value\nR{i + 1},17\n".encode()
        expected = digest_bytes(content)
        capture.agent.intent(operation, output, expected)
        try:
            write_store(db, operation, content, protected=protected, lose_reply=True)
        except LostReply:
            capture.agent.tool(operation, output, "attempt-1", "timeout")
        write_store(db, operation, content, protected=protected)
        capture.agent.tool(operation, output, "attempt-2", "api_completed")
        for row_id, actual in observe(db, operation):
            capture.observer.effect(operation, output, f"row:{row_id}", digest_bytes(actual))
            rows += 1
        capture.agent.claim(operation, output, expected)
    prefix = "baseline-" if protected else ""
    for name, data in zip(("agent.jsonl", "receipts.jsonl"), capture.snapshot()):
        with (root / (prefix + name)).open("xb") as stream:
            stream.write(data)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--operations", type=int, default=3,
                        help="number of synthetic exports per mode (1–100)")
    args = parser.parse_args(argv)
    if not 1 <= args.operations <= 100:
        parser.error("--operations must be between 1 and 100")
    try:
        args.destination.mkdir(mode=0o700)
    except FileExistsError:
        parser.error("destination already exists; choose a new directory")
    protected = run(args.destination, protected=True, operations=args.operations)
    naive = run(args.destination, protected=False, operations=args.operations)
    print(f"{args.operations} intended exports: protected={protected} committed rows, "
          f"naive={naive} committed rows")
    print("Compare agent.jsonl/receipts.jsonl with baseline-agent.jsonl/baseline-receipts.jsonl.")


if __name__ == "__main__":
    main()
