"""tests: schema, manifest integrity, segmentation, blob dedupe, ulids.

stdlib unittest only — run: python3 -m unittest discover tests
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ransom_note.blobs import BlobStore
from ransom_note.db import init_db
from ransom_note.ids import new_ulid
from ransom_note.segment import segment_phrases, syllable_estimate

ROOT = Path(__file__).resolve().parent.parent
DATA_JSON = Path.home() / "workspace/vercel-apps/player/data.json"


class TestSchema(unittest.TestCase):
    def test_tables_created(self):
        with tempfile.TemporaryDirectory() as d:
            conn = init_db(Path(d) / "t.db")
            tables = {r[0] for r in conn.execute(
                "select name from sqlite_master where type in ('table','view')")}
            for t in ("artist", "song", "stem", "phrase", "word", "host_slot",
                      "edl", "edl_event", "verdict", "ingest_stage", "blob"):
                self.assertIn(t, tables)

    def test_rights_class_check(self):
        with tempfile.TemporaryDirectory() as d:
            conn = init_db(Path(d) / "t.db")
            with self.assertRaises(Exception):
                conn.execute("insert into artist values ('x','y','[]','bogus',"
                             "null,'2026-01-01','test')")


class TestManifest(unittest.TestCase):
    def test_36_tracks_ids_resolve(self):
        manifest = json.loads((ROOT / "corpus-v1.json").read_text())
        self.assertEqual(manifest["track_count"], 36)
        self.assertEqual(len(manifest["tracks"]), 36)
        ids = [t["external_id"] for t in manifest["tracks"]]
        self.assertEqual(len(set(ids)), 36)
        self.assertTrue(all(t["rights_class"] == "private_only"
                            for t in manifest["tracks"]))
        self.assertEqual(sum(t["first_ingest"] for t in manifest["tracks"]), 1)
        if DATA_JSON.exists():
            data_ids = {t["id"] for t in json.loads(DATA_JSON.read_text())}
            for i in ids:
                self.assertIn(i, data_ids)
        artists = {}
        for t in manifest["tracks"]:
            artists[t["artist"]] = artists.get(t["artist"], 0) + 1
        self.assertEqual(artists, {"Glorb": 26, "Blorg": 9, "Kevin Gates": 1})


class TestRegister(unittest.TestCase):
    def test_register_without_filed_artist(self):
        # corpus-v2 manifest entries have no filed_artist; register must
        # fall back to artist instead of KeyError (watchdog, dec 12 2026)
        import math
        import wave
        from array import array
        from ransom_note.ingest import Ingest
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            wav_path = d / "mix.wav"
            with wave.open(str(wav_path), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                frames = array("h", [int(8000 * math.sin(i / 10))
                                     for i in range(16000)])
                w.writeframes(frames.tobytes())
            ing = Ingest(d / "t.db", d / "blobs", d / "work")
            result = ing.register({
                "external_id": "yt:test2", "artist": "Adele",
                "title": "Rolling in the Deep", "album": None,
                "duration_ms": 228000, "audio_url": wav_path.as_uri(),
                "permalink_url": None, "rights_class": "private_only"})
            self.assertIn("song_id", result)
            row = ing.conn.execute(
                "select name, aliases_json from artist").fetchone()
            self.assertEqual(row[0], "Adele")
            self.assertEqual(json.loads(row[1]), [])

    def test_separation_none_spoken_word(self):
        # oz dec 13 2026: clean spoken vocal skips demucs entirely;
        # vocal stem is the decoded source, no instrumental stem
        import math
        import wave
        from array import array
        from ransom_note.ingest import Ingest
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            wav_path = d / "lecture.wav"
            with wave.open(str(wav_path), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                frames = array("h", [int(8000 * math.sin(i / 10))
                                     for i in range(16000)])
                w.writeframes(frames.tobytes())
            ing = Ingest(d / "t.db", d / "blobs", d / "work")
            entry = {"external_id": "yt:watts", "artist": "Alan Watts",
                     "title": "Letting Go (part 2)", "album": None,
                     "duration_ms": 2649000, "audio_url": wav_path.as_uri(),
                     "permalink_url": None, "rights_class": "private_only",
                     "separation": "none"}
            ing.register(entry)
            result = ing.separate(entry)
            self.assertEqual(result["separation"], "none")
            kinds = [r[0] for r in ing.conn.execute(
                "select kind from stem order by kind")]
            self.assertEqual(kinds, ["mix", "vocal"])
            sep = ing.conn.execute(
                "select separation_json from stem where kind='vocal'"
            ).fetchone()[0]
            self.assertEqual(json.loads(sep)["method"], "none")


class TestSegmentation(unittest.TestCase):
    def words(self, specs):
        return [{"text": t, "start": s, "end": e, "segment": seg}
                for t, s, e, seg in specs]

    def test_gap_splits_phrases(self):
        w = self.words([("we", 0.0, 0.2, 0), ("could", 0.25, 0.5, 0),
                        ("but", 2.0, 2.2, 0), ("creep", 2.25, 2.7, 0)])
        phrases = segment_phrases(w)
        self.assertEqual([len(p) for p in phrases], [2, 2])

    def test_segment_boundary_with_gap_splits(self):
        w = self.words([("hello", 0.0, 0.4, 0), ("world", 0.8, 1.2, 1)])
        self.assertEqual(len(segment_phrases(w)), 2)

    def test_long_phrase_capped(self):
        w = self.words([(f"w{i}", i * 0.3, i * 0.3 + 0.25, 0) for i in range(40)])
        phrases = segment_phrases(w)
        self.assertTrue(all(len(p) <= 16 for p in phrases))
        self.assertEqual(sum(len(p) for p in phrases), 40)

    def test_syllables(self):
        self.assertEqual(syllable_estimate("creep"), 1)
        self.assertEqual(syllable_estimate("banana"), 3)
        self.assertEqual(syllable_estimate(""), 0)


class TestBlobs(unittest.TestCase):
    def test_dedupe_by_hash(self):
        with tempfile.TemporaryDirectory() as d:
            store = BlobStore(Path(d) / "blobs")
            sha1, p1, existed1 = store.put_bytes(b"same audio", "mp3")
            sha2, p2, existed2 = store.put_bytes(b"same audio", "mp3")
            self.assertEqual(sha1, sha2)
            self.assertEqual(p1, p2)
            self.assertFalse(existed1)
            self.assertTrue(existed2)
            self.assertEqual(len(list((Path(d) / "blobs").iterdir())), 1)


class TestUlids(unittest.TestCase):
    def test_shape_and_sortability(self):
        a, b = new_ulid(1000), new_ulid(2000)
        self.assertEqual(len(a), 26)
        self.assertLess(a, b)
        self.assertNotEqual(new_ulid(), new_ulid())


if __name__ == "__main__":
    unittest.main()


class TestSegmentStage(unittest.TestCase):
    def test_segment_inserts_phrases_and_words(self):
        import math
        import wave
        from array import array
        from ransom_note.db import now_iso
        from ransom_note.ids import new_ulid
        from ransom_note.ingest import Ingest
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ing = Ingest(d / "t.db", d / "blobs", d / "work")
            artist_id, song_id = new_ulid(), new_ulid()
            ing.conn.execute("insert into artist values (?,?,?,?,?,?,?)",
                             (artist_id, "Test", "[]", "own", None, now_iso(), "test"))
            ing.conn.execute(
                "insert into song (id,artist_id,title,external_id,rights_class,"
                "created_at,source) values (?,?,?,?,?,?,?)",
                (song_id, artist_id, "Song", "yt:test", "own", now_iso(), "test"))
            ing.conn.commit()
            wav_path = d / "vocal.wav"
            with wave.open(str(wav_path), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                frames = array("h", [int(8000 * math.sin(i / 10))
                                     for i in range(16000 * 4)])
                w.writeframes(frames.tobytes())
            ing.add_stem(song_id, "vocal", wav_path, "wav", None)
            (d / "work" / "yt_test.transcript.json").write_text(json.dumps({
                "words": [
                    {"text": "we", "start": 0.1, "end": 0.3, "prob": 0.9, "segment": 0},
                    {"text": "could", "start": 0.35, "end": 0.6, "prob": 0.8, "segment": 0},
                    {"text": "creep", "start": 2.0, "end": 2.5, "prob": 0.95, "segment": 1},
                ], "segments": []}))
            result = ing.segment({"external_id": "yt:test"})
            self.assertEqual(result, {"phrases": 2, "words": 3})
            rows = ing.conn.execute(
                "select text, word_ids_json from phrase order by start_s").fetchall()
            self.assertEqual([r[0] for r in rows], ["we could", "creep"])
            self.assertEqual(len(json.loads(rows[0][1])), 2)
            # idempotent re-run
            self.assertEqual(ing.segment({"external_id": "yt:test"}),
                             {"phrases": 2, "words": 3})
            self.assertEqual(ing.conn.execute(
                "select count(*) from word").fetchone()[0], 3)
