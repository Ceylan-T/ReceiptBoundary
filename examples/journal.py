"""Reopen a durable journal after a simulated lost response and record evidence."""
import argparse
from pathlib import Path

from receiptboundary.capture import digest_bytes
from receiptboundary.journal import DurableCapture

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("destination", type=Path, help="new directory")
args = parser.parse_args()
args.destination.mkdir(mode=0o700)
journal = args.destination / "capture.sqlite"
digest = digest_bytes(b"id,value\n1,42\n")
c = DurableCapture(journal, "journal-demo")
c.agent.intent("export", "result.csv", digest)
out = args.destination / "result.csv"
out.write_bytes(b"id,value\n1,42\n")
c.agent.tool("export", "result.csv", "a1", "timeout")
# A newly opened writer represents restart. Read the sink itself.
resumed = DurableCapture(journal, "journal-demo")
resumed.observer.effect("export", "result.csv", "observed-file-1", digest_bytes(out.read_bytes()))
resumed.agent.claim("export", "result.csv", digest)
resumed.export(args.destination / "snapshot")
print(journal)
