"""renderer v0 tests: edl validation, extraction accuracy, dsp math,
stretch duration, determinism, rights refusal. synthetic fixture only —
no corpus audio (spec §11: repo holds code + synthetic fixtures)."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ransom_note import db as dbmod
from ransom_note import dsp
from ransom_note.edl import EdlError, parse_edl, resolve, rights_check
from ransom_note.render import render

SR = 44100


def make_fixture(root: Path):
    """one artist/song, vocal stem = 440hz burst 1.0-2.0s in silence,
    instrumental = quiet 110hz bed. phrase core = the burst."""
    blobs = root / "blobs"
    blobs.mkdir()
    t = np.arange(3 * SR) / SR
    vocal = np.zeros((3 * SR, 2), dtype=np.float32)
    burst = (0.5 * np.sin(2 * np.pi * 440 * t[SR:2 * SR])).astype(np.float32)
    vocal[SR:2 * SR] = burst[:, None]
    bed = (0.2 * np.sin(2 * np.pi * 110 * t)).astype(np.float32)
    bed = np.stack([bed, bed], axis=1)
    hashes = {}
    for kind, audio in (("vocal", vocal), ("instrumental", bed)):
        p = blobs / f"{kind}.wav"
        dsp.write_wav(p, audio, SR)
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        p.rename(blobs / f"{h}.wav")
        hashes[kind] = h
    conn = dbmod.init_db(root / "test.db")
    now = dbmod.now_iso()
    conn.execute("insert into artist values ('a1','Test Artist','[]','private_only',null,?,null)", (now,))
    conn.execute("""insert into song (id,artist_id,title,external_id,duration_s,
                    rights_class,created_at) values ('s1','a1','Test Song','yt:test',3,'private_only',?)""", (now,))
    for kind, h in hashes.items():
        conn.execute("insert into blob values (?,?,?,?)",
                     (h, "wav", (blobs / f"{h}.wav").stat().st_size, now))
        conn.execute("""insert into stem (id,song_id,kind,blob_sha256,sample_rate,
                        channels,duration_s,created_at) values (?,?,?,?,?,?,?,?)""",
                     (f"stem-{kind}", "s1", kind, h, SR, 2, 3.0, now))
    conn.execute("""insert into phrase (id,stem_id,song_id,artist_id,start_s,end_s,
                    handle_pre_s,handle_post_s,text,confidence,created_at)
                    values ('p1','stem-vocal','s1','a1',1.0,2.0,0.2,0.2,'burst',0.99,?)""", (now,))
    conn.execute("""insert into word (id,phrase_id,stem_id,artist_id,start_s,end_s,
                    handle_pre_s,handle_post_s,text,lemma,confidence,created_at)
                    values ('w1','p1','stem-vocal','a1',1.0,1.5,0.05,0.05,'burst','burst',0.99,?)""", (now,))
    conn.commit()
    return conn, blobs


def base_edl(**over):
    d = {"title": "t", "host": {"external_id": "yt:test", "stem": "instrumental",
                                "start_s": 0, "duration_s": 3},
         "events": [{"phrase_id": "p1", "at_s": 0.5}]}
    d.update(over)
    return d


class TestEdlValidation(unittest.TestCase):
    def test_unknown_key(self):
        with self.assertRaises(EdlError):
            parse_edl(base_edl(bogus=1))

    def test_event_needs_exactly_one_ref(self):
        with self.assertRaises(EdlError):
            parse_edl(base_edl(events=[{"at_s": 0}]))
        with self.assertRaises(EdlError):
            parse_edl(base_edl(events=[{"phrase_id": "p1", "word_id": "w1"}]))

    def test_stretch_xor(self):
        with self.assertRaises(EdlError):
            parse_edl(base_edl(events=[{"phrase_id": "p1", "stretch_ratio": 2,
                                        "stretch_to_s": 2}]))

    def test_beat_anchor_needs_grid(self):
        with self.assertRaises(EdlError):
            parse_edl(base_edl(events=[{"phrase_id": "p1", "at_s": 0.5,
                                        "anchor": "beat"}]))

    def test_bad_engine_and_intent(self):
        with self.assertRaises(EdlError):
            parse_edl(base_edl(engine="magic"))
        with self.assertRaises(EdlError):
            parse_edl(base_edl(distribution_intent="everywhere"))


class TestRender(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn, self.blobs = make_fixture(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def _render(self, data):
        edl = resolve(self.conn, parse_edl(data))
        return render(edl, self.blobs)

    def test_extraction_accuracy(self):
        # burst core 1.0-2.0 placed at 0.5: energy in [0.5,1.5], bed-only before
        mix, rep = self._render(base_edl(loudness_match=False, duck_db=0,
                                         master_target_rms_db=-30))
        loud = dsp.rms_db(mix[int(0.6 * SR):int(1.4 * SR)])
        quiet = dsp.rms_db(mix[int(0.05 * SR):int(0.35 * SR)])
        self.assertGreater(loud - quiet, 6)
        ev = rep["events"][0]
        self.assertAlmostEqual(ev["at_s"], 0.5, places=3)
        # cut chosen inside handles: pre cut in [0.8,1.0], post in [2.0,2.2]
        self.assertTrue(0.8 <= ev["cut_pre_s"] <= 1.0)
        self.assertTrue(2.0 <= ev["cut_post_s"] <= 2.2)

    def test_stretch_duration_each_engine(self):
        for engine in ("rubberband", "ffmpeg", "phasevocoder"):
            x = np.random.default_rng(7).standard_normal((SR, 2)).astype(np.float32) * 0.1
            y = dsp.stretch_and_pitch(engine, x, SR, 1.5, 0)
            self.assertAlmostEqual(len(y) / SR, 1.5, delta=0.06, msg=engine)
            y = dsp.stretch_and_pitch(engine, x, SR, 1.0, 12)
            self.assertAlmostEqual(len(y) / SR, 1.0, delta=0.06, msg=engine)

    def test_pitch_shift_moves_energy_up(self):
        t = np.arange(SR) / SR
        x = np.stack([np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32) * 0.5
        for engine in ("rubberband", "ffmpeg", "phasevocoder"):
            y = dsp.stretch_and_pitch(engine, x, SR, 1.0, 12)
            spec = np.abs(np.fft.rfft(y[:, 0] * np.hanning(len(y))))
            peak_hz = np.argmax(spec) * SR / len(y)
            self.assertAlmostEqual(peak_hz, 880, delta=40, msg=engine)

    def test_crossfade_and_ducking_math(self):
        fin, fout = dsp.equal_power_fade(1000)
        np.testing.assert_allclose(fin ** 2 + fout ** 2, 1.0, atol=1e-5)
        env = dsp.duck_envelope(SR, SR, [(SR // 4, SR // 2, 6.0)])
        self.assertAlmostEqual(float(env[SR // 3]), dsp.db_to_lin(-6), places=3)
        self.assertEqual(float(env[0]), 1.0)
        self.assertEqual(float(env[-1]), 1.0)

    def test_determinism(self):
        mix1, rep1 = self._render(base_edl())
        mix2, rep2 = self._render(base_edl())
        self.assertEqual(rep1["edl_hash"], rep2["edl_hash"])
        np.testing.assert_array_equal(mix1, mix2)

    def test_rights_refusal_publish(self):
        edl = resolve(self.conn, parse_edl(
            base_edl(distribution_intent="publish")))
        with self.assertRaises(EdlError):
            rights_check(edl)
        edl = resolve(self.conn, parse_edl(
            base_edl(distribution_intent="share_private")))
        self.assertTrue(rights_check(edl))  # warning, not refusal
        edl = resolve(self.conn, parse_edl(base_edl()))
        self.assertEqual(rights_check(edl), [])

    def test_query_resolution(self):
        edl = resolve(self.conn, parse_edl(base_edl(events=[
            {"word_query": {"lemma": "burst"}, "at_s": 0}])))
        self.assertEqual(edl.events[0].source_id, "w1")
        with self.assertRaises(EdlError):
            resolve(self.conn, parse_edl(base_edl(events=[
                {"word_query": {"lemma": "nonexistent"}, "at_s": 0}])))

    def test_beat_quantize(self):
        mix, rep = self._render(base_edl(grid_bpm=120, events=[
            {"phrase_id": "p1", "at_s": 0.62, "anchor": "beat"}]))
        self.assertAlmostEqual(rep["events"][0]["at_s"], 0.5, places=3)


if __name__ == "__main__":
    unittest.main()
