"""per-word parameter notation (docs/word-params.md, oz dec 13 2026):
parser, gap override vs timing model, speed/hold stretch plumbing,
pitch/artist/gain, loud errors, plain-text regression."""
import unittest
from pathlib import Path
import tempfile

from ransom_note.say import (WordParamError, build_edl, choose,
                             load_candidates, parse_input,
                             tokenize_with_punct)
from tests.test_say import make_vocab_db


class ParseTest(unittest.TestCase):
    def test_plain_text_regression(self):
        text = "We NEVER love, the Money! don't stop..."
        parsed = parse_input(text)
        self.assertEqual([(p.token, p.punct) for p in parsed],
                         tokenize_with_punct(text))
        self.assertTrue(all(p.params is None for p in parsed))

    def test_all_params(self):
        [p] = parse_input(
            "money[gap=0.5:speed=0.7:pitch=4:gain=-3:artist=Tommy_Wright_III]")
        self.assertEqual(p.token, "money")
        self.assertEqual(p.params.gap, 0.5)
        self.assertEqual(p.params.speed, 0.7)
        self.assertEqual(p.params.pitch, 4.0)
        self.assertEqual(p.params.gain, -3.0)
        self.assertEqual(p.params.artist, "Tommy Wright III")

    def test_punct_either_side(self):
        a = parse_input("hello,[gap=0.8] water")
        b = parse_input("hello[gap=0.8], water")
        for parsed in (a, b):
            self.assertEqual(parsed[0].punct, ",")
            self.assertEqual(parsed[0].params.gap, 0.8)

    def test_hyphen_attaches_to_last(self):
        parsed = parse_input("well-known[gap=1]")
        self.assertEqual([p.token for p in parsed], ["well", "known"])
        self.assertIsNone(parsed[0].params)
        self.assertEqual(parsed[1].params.gap, 1.0)

    def test_negative_gap_allowed(self):
        [p] = parse_input("money[gap=-0.1]")
        self.assertEqual(p.params.gap, -0.1)

    def test_errors_name_token(self):
        bad = ["money[gpa=1]", "money[gap=abc]", "money[gap=99]",
               "money[speed=3]", "money[]", "money[gap=1:gap=2]",
               "money[gap=1", "[gap=1]", "money[speed=1:hold=1]",
               "money[gap]", "money[artist=]", "money]gap=1["]
        for text in bad:
            with self.assertRaises(WordParamError, msg=text) as cm:
                parse_input(text)
            self.assertIn(text.split()[0], str(cm.exception))


class PlumbingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_vocab_db(Path(self.tmp.name))
        self.by_lemma = load_candidates(self.conn)

    def tearDown(self):
        self.tmp.cleanup()

    def _edl(self, text, **kw):
        parsed = parse_input(text)
        choices = choose([p.token for p in parsed], self.by_lemma,
                         puncts=[p.punct for p in parsed],
                         params=[p.params for p in parsed])
        return choices, build_edl(text, choices, **kw)

    def test_gap_override_beats_model_and_offset(self):
        _, edl = self._edl("the[gap=0.5] money love",
                           gap_s=0.1, timing="model")
        self.assertEqual(edl.events[1].gap_s, 0.5)   # explicit wins
        self.assertNotEqual(edl.events[2].gap_s, 0.5)  # model elsewhere

    def test_gap_after_skipped_word_lands_on_next_said(self):
        _, edl = self._edl("the[gap=0.7] refrigerator money")
        self.assertEqual(len(edl.events), 2)
        self.assertEqual(edl.events[1].gap_s, 0.7)

    def test_speed_is_inverse_stretch(self):
        _, edl = self._edl("money[speed=0.5] love[speed=2]")
        self.assertEqual(edl.events[0].stretch_ratio, 2.0)
        self.assertEqual(edl.events[1].stretch_ratio, 0.5)

    def test_hold_pitch_gain(self):
        _, edl = self._edl("money[hold=1.2:pitch=4:gain=-3]", pitch=1.0)
        e = edl.events[0]
        self.assertEqual(e.stretch_to_s, 1.2)
        self.assertEqual(e.pitch_semitones, 5.0)  # global + per-word
        self.assertEqual(e.gain_db, -3.0)

    def test_artist_pin_and_pin_miss_skips(self):
        choices, _ = self._edl("money[artist=Alpha]")
        self.assertEqual(choices[0].candidate.artist, "Alpha")
        choices, _ = self._edl("love[artist=Alpha]")  # only Beta has it
        self.assertIsNone(choices[0].candidate)


if __name__ == "__main__":
    unittest.main()
