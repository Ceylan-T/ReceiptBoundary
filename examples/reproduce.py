"""Create deterministic replay fixtures and inspectable files, never overwrite.

Run: python examples/reproduce.py NEW_DIRECTORY

The agent and post-write timeout are simulated. File writes and the final
filesystem error are real. The observer re-reads bytes from disk, not tool
responses. It is a separate read path in the same process, not a trust boundary.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path


PAYLOADS = {
    "index.json": b'{"batch":17}\n',
    "summary.csv": b"batch,rows\n17,2\n",
    "results.csv": b"id,value\n01,10\n02,12\n",
    "report.txt": b"Export complete\n",
}


def digest(data):
    return "sha256:" + sha256(data).hexdigest()


def export(directory, attempt, payload, *, lose_reply=False):
    directory.mkdir(exist_ok=True)
    with (directory / attempt).open("xb") as f:
        f.write(payload)
    if lose_reply:
        raise TimeoutError("injected after closing the file")


def observe(directory, root):
    """Discover distinct copies, preserving their identities even for equal bytes."""
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            yield dict(effect_id=path.relative_to(root).as_posix(),
                       digest=digest(path.read_bytes()))


def collect(root, incident):
    run = "incident" if incident else "baseline"
    store = root / run
    store.mkdir()
    agent, receipts = [], []

    def emit(output, kind, **fields):
        seq = len(agent) + len(receipts) + 1
        stream = receipts if kind == "effect" else agent
        stream.append(dict(seq=seq, kind=kind, run_id=run,
                           operation_id="export", output_id=output, **fields))

    for output, payload in PAYLOADS.items():
        directory = store / output
        blocked = incident and output == "report.txt"
        retry = incident and output == "results.csv"
        delayed = incident and output in ("summary.csv", "results.csv")
        if blocked:
            # A regular file at the requested directory path blocks mkdir.
            directory.write_bytes(b"not a directory\n")
        expected = digest(payload)
        emit(output, "intent", digest=expected)
        try:
            export(directory, "copy-1", payload, lose_reply=retry)
        except TimeoutError:
            if not retry:
                raise
            emit(output, "tool_outcome", attempt_id="a1", outcome="timeout")
            # Intentionally unsafe policy, for illustration only.
            export(directory, "copy-2", payload)
            emit(output, "tool_outcome", attempt_id="a2", outcome="api_completed")
        except FileExistsError:
            if not blocked:
                raise
            emit(output, "tool_outcome", attempt_id="a1", outcome="tool_error")
        else:
            emit(output, "tool_outcome", attempt_id="a1", outcome="api_completed")

        # The deliberately faulty agent claims success even on a tool error.
        if delayed:
            emit(output, "claim", digest=expected)
        for evidence in observe(directory, root):
            emit(output, "effect", **evidence)
        if not delayed:
            emit(output, "claim", digest=expected)

    prefix = "" if incident else "baseline-"
    for name, stream in [("agent", agent), ("receipts", receipts)]:
        path = root / (prefix + name + ".jsonl")
        with path.open("x", encoding="utf-8", newline="\n") as f:
            for row in stream:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    destination = parser.parse_args().destination
    try:
        destination.mkdir()
    except FileExistsError:
        parser.error("destination already exists; choose a new directory")
    collect(destination, incident=False)
    collect(destination, incident=True)
