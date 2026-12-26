"""tests: blob alignment to la.playa media (wave4 add-on).

only byte-identical blobs align; apply snapshots before symlinking,
rollback restores, check catches drift. a same-song-different-bytes
media file must never align.

run: python3 -m unittest discover tests
"""
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import blob_alignment as ba


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.blobs = root / "blobs"
        self.media = root / "music-audio"
        (self.media / "youtube").mkdir(parents=True)
        self.blobs.mkdir()
        self.rollback = root / "rollback"
        self.db = root / "ransom.db"

        self.identical = b"identical mix bytes" * 100
        self.differ_ransom = b"ransom re-encode" * 100
        self.differ_media = b"la.playa original, other encode" * 100
        self.stem = b"demucs vocal stem" * 100

        (self.media / "youtube" / "Artist - Same [AAAAAAAAAAA].mp3"
         ).write_bytes(self.identical)
        (self.media / "youtube" / "Artist - Diff [BBBBBBBBBBB].mp3"
         ).write_bytes(self.differ_media)
        for data in (self.identical, self.differ_ransom, self.stem):
            (self.blobs / f"{sha(data)}.mp3").write_bytes(data)

        conn = sqlite3.connect(self.db)
        conn.executescript("""
            create table artist (id text, name text);
            create table song (id text, artist_id text, title text,
                               external_id text);
            create table blob (sha256 text, ext text, bytes integer);
            create table stem (id text, song_id text, kind text,
                               blob_sha256 text);
        """)
        conn.execute("insert into artist values ('a1', 'Artist')")
        rows = [
            ("s1", "Same", "yt:AAAAAAAAAAA", "mix", self.identical),
            ("s1", "Same", "yt:AAAAAAAAAAA", "vocal", self.stem),
            ("s2", "Diff", "yt:BBBBBBBBBBB", "mix", self.differ_ransom),
            ("s3", "Gone", "yt:CCCCCCCCCCC", "mix", self.stem),
        ]
        seen_songs, seen_blobs = set(), set()
        for song_id, title, ext_id, kind, data in rows:
            if song_id not in seen_songs:
                conn.execute("insert into song values (?,?,?,?)",
                             (song_id, "a1", title, ext_id))
                seen_songs.add(song_id)
            if sha(data) not in seen_blobs:
                conn.execute("insert into blob values (?,?,?)",
                             (sha(data), "mp3", len(data)))
                seen_blobs.add(sha(data))
            conn.execute("insert into stem values (?,?,?,?)",
                         (f"{song_id}-{kind}", song_id, kind, sha(data)))
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()


class TestAudit(Fixture):
    def test_only_byte_identical_aligns(self):
        manifest = ba.audit(self.db, self.media)
        self.assertEqual(manifest["totals"]["aligned_blobs"], 1)
        self.assertEqual(manifest["matches"][0]["sha256"],
                         sha(self.identical))
        cats = manifest["songs_by_mix_alignment"]
        self.assertEqual(cats["mix_byte_identical_in_media"], 1)
        self.assertEqual(cats["song_in_media_mix_bytes_differ"], 1)
        self.assertEqual(cats["song_absent_from_media"], 1)


class TestApplyRollback(Fixture):
    def test_apply_symlinks_and_rollback_restores(self):
        manifest = ba.audit(self.db, self.media)
        blob = self.blobs / f"{sha(self.identical)}.mp3"
        lines = ba.apply_alignment(self.blobs, self.media, manifest,
                                   self.rollback)
        self.assertEqual(len(lines), 1)
        self.assertTrue(blob.is_symlink())
        self.assertEqual(blob.read_bytes(), self.identical)
        self.assertEqual(
            (self.rollback / blob.name).read_bytes(), self.identical)
        # idempotent
        ba.apply_alignment(self.blobs, self.media, manifest, self.rollback)
        self.assertEqual(
            ba.check_alignment(self.blobs, self.media, manifest,
                               db_path=self.db), [])
        ba.rollback_alignment(self.blobs, manifest, self.rollback)
        self.assertFalse(blob.is_symlink())
        self.assertEqual(blob.read_bytes(), self.identical)

    def test_check_catches_dangling_link(self):
        manifest = ba.audit(self.db, self.media)
        ba.apply_alignment(self.blobs, self.media, manifest, self.rollback)
        (self.media / "youtube" / "Artist - Same [AAAAAAAAAAA].mp3").unlink()
        problems = ba.check_alignment(self.blobs, self.media, manifest)
        self.assertTrue(any("dangling" in p for p in problems))

    def test_apply_refuses_media_hash_mismatch(self):
        manifest = ba.audit(self.db, self.media)
        media_file = self.media / manifest["matches"][0]["media_path"]
        media_file.write_bytes(b"tampered" * 100)
        with self.assertRaises(SystemExit):
            ba.apply_alignment(self.blobs, self.media, manifest,
                               self.rollback)
        blob = self.blobs / f"{sha(self.identical)}.mp3"
        self.assertFalse(blob.is_symlink())
        self.assertEqual(blob.read_bytes(), self.identical)


if __name__ == "__main__":
    unittest.main()
