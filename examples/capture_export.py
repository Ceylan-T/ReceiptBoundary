"""Capture a successful local write despite a simulated lost acknowledgement.

The separate store read checks actual bytes, not the return value of a tool.
This is a one-process example, not independent authentication.
Run with: python examples/capture_export.py NEW_DIRECTORY
"""
import argparse
from pathlib import Path

from receiptboundary.capture import Capture, digest_bytes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    root = parser.parse_args().destination
    root.mkdir(mode=0o700)
    capture = Capture("example")
    payload = b"sample,reading\nA01,17\n"
    capture.agent.intent("export", "results.csv", digest_bytes(payload))
    path = root / "results.csv"
    with path.open("xb") as sink:
        sink.write(payload)
    capture.agent.tool("export", "results.csv", "a1", "timeout")
    capture.agent.claim("export", "results.csv", digest_bytes(payload))
    # Independent read path records evidence only after seeing the actual bytes.
    capture.observer.effect("export", "results.csv", "store/results.csv",
                            digest_bytes(path.read_bytes()))
    print(*capture.export(root / "capture"), sep="\n")


if __name__ == "__main__":
    main()
