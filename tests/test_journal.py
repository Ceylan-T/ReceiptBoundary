"""Durable journal process-boundary and crash recovery regressions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from receiptboundary.audit import InputError, audit
from receiptboundary.capture import digest_bytes
from receiptboundary.journal import DurableCapture, read_snapshot


WRITE = r"""
import sys
from receiptboundary.journal import DurableCapture
from receiptboundary.capture import digest_bytes
db, worker = sys.argv[1:]
c = DurableCapture(db, 'run')
d = digest_bytes(b'example')
for i in range(12):
    out = worker + ":" + str(i)
    c.agent.intent('export',out,d)
    c.agent.tool('export',out,'a1','timeout')
    c.observer.effect('export',out,'effect:'+out,d)
    c.agent.claim('export',out,d)
"""


class JournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "journal.sqlite"
        self.c = DurableCapture(self.db, "run")
        self.digest = digest_bytes(b"demo")

    def test_restart_and_role_api(self):
        self.assertEqual(self.c.agent.intent("op", "x", self.digest), 1)
        c2 = DurableCapture(self.db, "run")
        self.assertEqual(c2.agent.tool("op", "x", "a1", "timeout"), 2)
        self.assertEqual(self.c.observer.effect("op", "x", "one", self.digest), 3)
        self.assertEqual(c2.agent.claim("op", "x", self.digest), 4)
        self.assertEqual(read_snapshot(self.db), self.c.snapshot())
        self.assertFalse(audit(*read_snapshot(self.db))["has_findings"])
        a, b = c2.export(self.root / "export")
        self.assertEqual((a.read_bytes(), b.read_bytes()), c2.snapshot())
        self.assertRaises(FileExistsError, c2.export, self.root / "export")

    def test_identity_and_no_gap(self):
        self.assertRaises(InputError, DurableCapture, self.db, "another-run")
        with self.assertRaises(InputError):
            self.c.agent.claim("op","x",self.digest)
        self.assertEqual(self.c.agent.intent("op","x",self.digest), 1)
        with self.assertRaises(InputError):
            self.c.agent.intent("op","x",self.digest)
        with self.assertRaises(InputError):
            self.c.agent.tool("op","x","a1","not-status")
        self.assertEqual(self.c.observer.effect("op","x","one",self.digest), 2)
        self.assertEqual(self.c.observer.effect("op","x","one",self.digest), 3)
        self.assertFalse(audit(*self.c.snapshot())["has_findings"])

    def test_multiple_producers(self):
        procs = [subprocess.Popen([sys.executable, "-c", WRITE, str(self.db), str(i)])
                 for i in range(4)]
        try:
            # All readers see a contiguous prefix across streams, even with
            # several independent producers committing separate transactions.
            for _ in range(12):
                a, r = read_snapshot(self.db)
                seqs = sorted(json.loads(line)["seq"] for line in (a+r).splitlines())
                self.assertEqual(seqs,list(range(1,len(seqs)+1)))
            for p in procs:
                self.assertEqual(p.wait(timeout=30),0)
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        a,r = read_snapshot(self.db)
        self.assertEqual(len((a+r).splitlines()),192)
        self.assertFalse(audit(a,r)["has_findings"])

    def test_aborted_transaction(self):
        self.c.agent.intent("op","x",self.digest)
        before = self.c.snapshot()
        script = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute('BEGIN IMMEDIATE')
db.execute("INSERT INTO events VALUES (2,'agent','claim','op','x',?)", (b'bad\\n',))
os._exit(17)
"""
        p = subprocess.run([sys.executable, "-c", script, str(self.db)])
        self.assertEqual(p.returncode,17)
        restored = DurableCapture(self.db,"run")
        self.assertEqual(restored.snapshot(),before)
        self.assertEqual(restored.agent.tool("op","x","a1","timeout"),2)

    def test_read_only_missing_and_limits(self):
        missing = self.root / "missing.sqlite"
        with self.assertRaises(InputError):
            read_snapshot(missing)
        self.assertFalse(missing.exists())
        self.c.agent.intent("op","x",self.digest)
        with patch("receiptboundary.journal.MAX_EVENTS", 1):
            with self.assertRaises(InputError):
                self.c.agent.tool("op","x","a1","timeout")
        with patch("receiptboundary.journal.MAX_BYTES", 1):
            with self.assertRaises(InputError):
                read_snapshot(self.db)

    def test_cli(self):
        def run(*args):
            return subprocess.run([sys.executable, "-m", "receiptboundary.journal",
                                   *map(str,args)],capture_output=True)
        self.assertEqual(run("init",self.db,"--run-id","run").returncode,0)
        self.c.agent.intent("op","x",self.digest)
        p=run("inspect",self.db)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)["agent_events"],1)
        self.assertEqual(run("export",self.db,"--output",self.root/"copy").returncode,0)
        self.assertEqual(run("export",self.db,"--output",self.root/"copy").returncode,2)
