"""timing model tests: features, clamp, determinism, disable flag,
training smoke on a synthetic db. no corpus needed."""
import random
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ransom_note import db as dbmod
from ransom_note.say import build_edl, choose, load_candidates, \
    tokenize_with_punct
from ransom_note.timing import (FEATURE_NAMES, GAP_MAX_S, GAP_MIN_S,
                                WordSide, features, predict_gap, train)
from tests.test_say import make_vocab_db


def side(lemma, dur=0.3, artist="Alpha"):
    return WordSide(lemma, dur, 0.9, -18.0, None, artist)


class FeaturesTest(unittest.TestCase):
    def test_shape_and_function_words(self):
        x = features(side("the"), side("money"))
        self.assertEqual(len(x), len(FEATURE_NAMES))
        self.assertEqual(x[FEATURE_NAMES.index("prev_function")], 1.0)
        self.assertEqual(x[FEATURE_NAMES.index("next_function")], 0.0)

    def test_punct_tokenize(self):
        self.assertEqual(
            tokenize_with_punct("we never love, the money. d!"),
            [("we", ""), ("never", ""), ("love", ","),
             ("the", ""), ("money", "."), ("d", "!")])


class PredictTest(unittest.TestCase):
    def test_clamp_and_punctuation_pause(self):
        plain = predict_gap(side("money"), side("we"))
        period = predict_gap(side("money"), side("we"), punct=".")
        self.assertGreater(period, plain + 0.2)
        self.assertLessEqual(period, GAP_MAX_S)
        self.assertGreaterEqual(plain, GAP_MIN_S)

    def test_deterministic_and_repeats_vary(self):
        gaps1 = [predict_gap(side("d"), side("d", artist="Beta"),
                             rng=random.Random(f"t:{i}"))
                 for i in range(8)]
        gaps2 = [predict_gap(side("d"), side("d", artist="Beta"),
                             rng=random.Random(f"t:{i}"))
                 for i in range(8)]
        self.assertEqual(gaps1, gaps2)          # deterministic
        self.assertGreater(len(set(gaps1)), 1)  # repeats don't collapse

    def test_speechiness_zero_is_tight(self):
        g = predict_gap(side("money"), side("we"), punct=".",
                        speechiness=0.0)
        self.assertLess(g, 0.05)


class SayIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_vocab_db(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _choices(self, text):
        tp = tokenize_with_punct(text)
        return choose([t for t, _ in tp], load_candidates(self.conn),
                      puncts=[p for _, p in tp])

    def test_constant_timing_restores_exact_gap(self):
        edl = build_edl("the money love", self._choices("the money love"),
                        gap_s=0.07, timing="constant")
        self.assertEqual([e.gap_s for e in edl.events], [0.07] * 3)

    def test_model_timing_varies_and_breathes_at_period(self):
        text = "the money. love money"
        edl = build_edl(text, self._choices(text), timing="model")
        gaps = [e.gap_s for e in edl.events]
        self.assertGreater(gaps[2], gaps[1] + 0.15)  # period pause
        edl2 = build_edl(text, self._choices(text), timing="model")
        self.assertEqual(gaps, [e.gap_s for e in edl2.events])


class TrainSmokeTest(unittest.TestCase):
    def test_train_on_synthetic_db(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            conn = dbmod.init_db(root / "t.db")
            now = dbmod.now_iso()
            conn.execute("insert into blob values ('x','wav',0,?)", (now,))
            conn.execute("insert into artist values ('a1','Alpha','[]',"
                         "'private_only',null,?,null)", (now,))
            for si in range(6):
                conn.execute(
                    "insert into song (id,artist_id,title,external_id,"
                    "rights_class,created_at) values (?,?,?,?,'private_only',?)",
                    (f"s{si}", "a1", f"Song {si}", f"yt:{si}", now))
                conn.execute(
                    "insert into stem (id,song_id,kind,blob_sha256,"
                    "created_at) values (?,?, 'vocal','x',?)",
                    (f"st{si}", f"s{si}", now))
                t = 0.0
                for pi in range(3):
                    conn.execute(
                        "insert into phrase (id,stem_id,song_id,artist_id,"
                        "start_s,end_s,text,created_at) "
                        "values (?,?,?,?,?,?,'p',?)",
                        (f"p{si}-{pi}", f"st{si}", f"s{si}", "a1",
                         t, t + 2, now))
                    for wi, lemma in enumerate(
                            ["we", "never", "love", "the", "money"]):
                        conn.execute(
                            "insert into word (id,phrase_id,stem_id,"
                            "artist_id,start_s,end_s,text,lemma,"
                            "duration_s,confidence,created_at) "
                            "values (?,?,?,?,?,?,?,?,0.3,0.9,?)",
                            (f"w{si}-{pi}-{wi}", f"p{si}-{pi}", f"st{si}",
                             "a1", t, t + 0.3, lemma, lemma, now))
                        t += 0.3 + (0.02 * wi)
                    t += 0.5
            conn.commit(); conn.close()
            stats = train(root / "t.db", root / "w.json")
            self.assertGreater(stats["pairs"], 50)
            self.assertTrue((root / "w.json").exists())
            self.assertIn("holdout_mae_s", stats)
            # spoken calibration evidence rides every train; the
            # synthetic corpus has no spoken artists
            self.assertEqual(stats["spoken_pairs"], 0)
            self.assertIsNone(stats["spoken_in_phrase_zero_frac"])
            self.assertIsNone(stats["spoken_phrase_final_median_s"])


if __name__ == "__main__":
    unittest.main()
