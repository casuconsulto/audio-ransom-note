"""word-instance feedback flags (oz dec 13 2026).

covers: flag persistence + latest-verdict-wins, ranking exclusion,
all-flagged least-flagged fallback, cut_off/great soft weights,
flags.db path resolution (sync-clobber protection: beside the
resolved ransom.db, never inside it), merge union, and the web
/api/flag auth gate.
"""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ransom_note.flags import (flags_path_for, load_flags,  # noqa: E402
                               merge_flags, record_flag)
from ransom_note.say import Candidate, choose  # noqa: E402


def cand(word_id, conf=0.9, dur=0.35, artist="A", song_id="s1"):
    return Candidate(word_id=word_id, lemma="bitch", artist=artist,
                     song="song", song_id=song_id, confidence=conf,
                     duration_s=dur)


class TestFlagStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "flags.db"

    def tearDown(self):
        self.dir.cleanup()

    def test_persistence_and_latest_wins(self):
        record_flag(self.path, "w1", "wrong")
        record_flag(self.path, "w1", "wrong")
        flags = load_flags(self.path)
        self.assertTrue(flags["w1"].wrong)
        self.assertEqual(flags["w1"].wrong_count, 2)
        # changed mind is a new row; latest verdict is effective
        record_flag(self.path, "w1", "great")
        flags = load_flags(self.path)
        self.assertFalse(flags["w1"].wrong)
        self.assertEqual(flags["w1"].verdict, "great")
        self.assertEqual(flags["w1"].wrong_count, 2)

    def test_unknown_verdict_and_empty_word_id(self):
        with self.assertRaises(ValueError):
            record_flag(self.path, "w1", "meh")
        with self.assertRaises(ValueError):
            record_flag(self.path, "", "wrong")

    def test_missing_file_is_no_flags(self):
        self.assertEqual(load_flags(self.path), {})

    def test_merge_is_union_never_clobber(self):
        other = Path(self.dir.name) / "box-flags.db"
        record_flag(self.path, "vm-only", "wrong")
        record_flag(other, "box-only", "wrong")
        self.assertEqual(merge_flags(other, self.path), 1)
        self.assertEqual(merge_flags(other, self.path), 0)  # idempotent
        flags = load_flags(self.path)
        self.assertIn("vm-only", flags)
        self.assertIn("box-only", flags)

    def test_path_beside_resolved_db_not_inside_it(self):
        # preview layout: ransom.db is a symlink into the prod root,
        # so both instances resolve to one shared flags.db, and
        # corpus sync (blobs/ + ransom.db only) cannot overwrite it
        prod = Path(self.dir.name) / "ransom"
        preview = Path(self.dir.name) / "ransom-preview"
        prod.mkdir(); preview.mkdir()
        (prod / "ransom.db").touch()
        (preview / "ransom.db").symlink_to(prod / "ransom.db")
        self.assertEqual(flags_path_for(preview / "ransom.db"),
                         prod.resolve() / "flags.db")
        self.assertEqual(flags_path_for(prod / "ransom.db"),
                         prod.resolve() / "flags.db")


class TestRankingWithFlags(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "flags.db"

    def tearDown(self):
        self.dir.cleanup()

    def test_wrong_instance_excluded(self):
        # best instance flagged wrong -> next best wins, no fallback mark
        record_flag(self.path, "best", "wrong")
        pool = {"bitch": [cand("best", conf=0.99), cand("ok", conf=0.8)]}
        [choice] = choose(["bitch"], pool, flags=load_flags(self.path))
        self.assertEqual(choice.candidate.word_id, "ok")
        self.assertFalse(choice.flagged_fallback)

    def test_all_flagged_least_flagged_fallback(self):
        record_flag(self.path, "best", "wrong")
        record_flag(self.path, "best", "wrong")
        record_flag(self.path, "ok", "wrong")
        pool = {"bitch": [cand("best", conf=0.99), cand("ok", conf=0.8)]}
        [choice] = choose(["bitch"], pool, flags=load_flags(self.path))
        self.assertEqual(choice.candidate.word_id, "ok")
        self.assertTrue(choice.flagged_fallback)

    def test_cut_off_demotes_great_boosts(self):
        pool = {"bitch": [cand("a", conf=0.9), cand("b", conf=0.85)]}
        record_flag(self.path, "a", "cut_off")
        [choice] = choose(["bitch"], pool, flags=load_flags(self.path))
        self.assertEqual(choice.candidate.word_id, "b")
        record_flag(self.path, "a", "great")  # latest wins, boost back
        [choice] = choose(["bitch"], pool, flags=load_flags(self.path))
        self.assertEqual(choice.candidate.word_id, "a")

    def test_no_flags_unchanged(self):
        pool = {"bitch": [cand("a", conf=0.9), cand("b", conf=0.8)]}
        [choice] = choose(["bitch"], pool)
        self.assertEqual(choice.candidate.word_id, "a")
        self.assertFalse(choice.flagged_fallback)


class TestFlagApiAuth(unittest.TestCase):
    """unauthenticated /api/flag must 401 before touching storage."""

    def test_flag_requires_auth(self):
        sys.path.insert(0, str(ROOT / "web"))
        os.environ.setdefault(
            "RANSOM_PASSCODE_HASH",
            hashlib.sha256(b"test-pass").hexdigest())
        import server

        class FakeHandler(server.Handler):
            def __init__(self):  # skip socket plumbing
                self.headers = {}
                self.path = "/api/flag"
                self.command = "POST"
                self.client_address = ("127.0.0.1", 0)
                self.sent = None

            def _body_json(self):
                return {"word_id": "x", "verdict": "wrong"}

            def _json(self, code, obj, extra=None):
                self.sent = (code, obj)

        handler = FakeHandler()
        handler.do_POST()
        self.assertEqual(handler.sent[0], 401)


if __name__ == "__main__":
    unittest.main()
