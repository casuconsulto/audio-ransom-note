"""tests: sync-corpus.sh temp files stay off /tmp.

vm /tmp is a 512M tmpfs shared with other work; sqlite merge/snapshot
temp files there hit "database or disk is full" dec 16 2026 ~22:08 cst
while both real disks had room. temp files belong under work/tmp.

run: python3 -m unittest discover tests
"""
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "sync-corpus.sh"


class TestSyncCorpusTmp(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()

    def test_no_tmp_mktemp(self):
        self.assertNotIn("mktemp /tmp", self.text)

    def test_temp_under_work_tmp(self):
        self.assertIn("mkdir -p work/tmp", self.text)
        self.assertIn('TMPDIR="$PWD/work/tmp"', self.text)
        self.assertIn("mktemp work/tmp/ransom-box-flags", self.text)
        self.assertIn("mktemp work/tmp/ransom-db-snap", self.text)


if __name__ == "__main__":
    unittest.main()
