"""say driver + coverage tests: tokenizer, silent skips, ranking
determinism, coverage counting. synthetic db fixture only."""
import tempfile
import unittest
from pathlib import Path

from ransom_note import db as dbmod
from ransom_note.coverage import coverage_stats
from ransom_note.say import (Candidate, build_edl, choose,
                             load_candidates, load_candidates_for,
                             tokenize)


def make_vocab_db(root: Path):
    """two artists/songs; 'the' has a sane instance and an absurd 5.7s
    one; 'don't' exists only with its apostrophe."""
    conn = dbmod.init_db(root / "t.db")
    now = dbmod.now_iso()
    conn.execute("insert into blob values ('x','wav',0,?)", (now,))
    for aid, name in (("a1", "Alpha"), ("a2", "Beta")):
        conn.execute("insert into artist values (?,?, '[]','private_only',"
                     "null,?,null)", (aid, name, now))
        conn.execute("insert into song (id,artist_id,title,external_id,"
                     "rights_class,created_at) values (?,?,?,?,'private_only',?)",
                     (f"s-{aid}", aid, f"Song {name}", f"yt:{aid}", now))
        conn.execute("insert into stem (id,song_id,kind,blob_sha256,"
                     "created_at) values (?,?, 'vocal','x',?)",
                     (f"stem-{aid}", f"s-{aid}", now))
        conn.execute("insert into phrase (id,stem_id,song_id,artist_id,"
                     "start_s,end_s,text,created_at) "
                     "values (?,?,?,?,0,10,'p',?)",
                     (f"p-{aid}", f"stem-{aid}", f"s-{aid}", aid, now))
    words = [  # id, artist, lemma, confidence, duration_s
        ("w-the-good", "a1", "the", 0.90, 0.20),
        ("w-the-absurd", "a1", "the", 0.99, 5.70),
        ("w-money-a", "a1", "money", 0.95, 0.30),
        ("w-money-b", "a2", "money", 0.95, 0.30),
        ("w-dont", "a2", "don't", 0.99, 0.25),
        ("w-love", "a2", "love", 0.80, 0.30),
    ]
    for wid, aid, lemma, conf, dur in words:
        conn.execute(
            "insert into word (id,phrase_id,stem_id,artist_id,start_s,end_s,"
            "text,lemma,duration_s,confidence,created_at) "
            "values (?,?,?,?,0,?,?,?,?,?,?)",
            (wid, f"p-{aid}", f"stem-{aid}", aid, dur, lemma, lemma, dur,
             conf, now))
    conn.commit()
    return conn


class TokenizeTest(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(
            tokenize("We NEVER love the Money!"),
            ["we", "never", "love", "the", "money"])
        self.assertEqual(tokenize("don’t stop, well-known ‘em"),
                         ["don't", "stop", "well", "known", "'em"])
        self.assertEqual(tokenize("  ...  "), [])

    def test_normalize_and_numbers(self):
        # oz dec 18 2026: normalize strings, numbers to word form
        self.assertEqual(tokenize("Beyoncé & 343"),
                         ["beyonce", "and", "three", "hundred",
                          "forty", "three"])
        self.assertEqual(tokenize("1st place, 21st"),
                         ["first", "place", "twenty", "first"])
        self.assertEqual(tokenize("3.14"), ["three", "point", "one",
                                            "four"])
        self.assertEqual(tokenize("$5.50, 50% off"),
                         ["five", "dollars", "fifty", "cents",
                          "fifty", "percent", "off"])
        self.assertEqual(tokenize("2026"),
                         ["two", "thousand", "twenty", "six"])
        self.assertEqual(tokenize("-5"), ["minus", "five"])
        self.assertEqual(tokenize("1,000,000"), ["one", "million"])


class ChooseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_vocab_db(Path(self.tmp.name))
        self.by_lemma = load_candidates(self.conn)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_words_skip(self):
        choices = choose(["the", "refrigerator", "money"], self.by_lemma)
        self.assertIsNotNone(choices[0].candidate)
        self.assertIsNone(choices[1].candidate)
        self.assertIsNotNone(choices[2].candidate)

    def test_duration_sanity_beats_confidence(self):
        # 0.99-conf 5.7s "the" must lose to the sane 0.90 one
        [choice] = choose(["the"], self.by_lemma)
        self.assertEqual(choice.candidate.word_id, "w-the-good")

    def test_apostrophe_insensitive(self):
        [choice] = choose(["dont"], self.by_lemma)
        self.assertEqual(choice.candidate.word_id, "w-dont")

    def test_artist_variety(self):
        # equal money instances: after an Alpha word, Beta wins
        choices = choose(["the", "money"], self.by_lemma)
        self.assertEqual(choices[1].candidate.artist, "Beta")
        # --artist bias overrides variety
        choices = choose(["the", "money"], self.by_lemma,
                         artist_bias="Alpha")
        self.assertEqual(choices[1].candidate.artist, "Alpha")

    def test_quality_floor_excludes_short_low_conf(self):
        # oz dec 13 2026: repeated word + artist bias must not drag
        # selection into short/low-confidence truncated instances
        # while a sane instance exists.
        def cand(wid, artist, conf, dur):
            return Candidate(word_id=wid, lemma="bitch", artist=artist,
                             song="S", song_id=f"s-{artist}",
                             confidence=conf, duration_s=dur)
        pool = {"bitch": [cand("good", "Alpha", 0.95, 0.34),
                          cand("short", "Beta", 0.57, 0.14),
                          cand("lowconf", "Beta", 0.30, 0.30)]}
        for seed in range(6):
            choices = choose(["bitch"] * 6, pool, seed=seed,
                             artist_bias="Beta")
            self.assertTrue(all(c.candidate.word_id == "good"
                                for c in choices), seed)

    def test_quality_floor_fallback_keeps_coverage(self):
        # nothing clears the floor: word still says (bad > silent)
        pool = {"bitch": [Candidate(word_id="only", lemma="bitch",
                                    artist="Beta", song="S",
                                    song_id="s-beta", confidence=0.30,
                                    duration_s=0.14)]}
        [choice] = choose(["bitch"], pool)
        self.assertEqual(choice.candidate.word_id, "only")

    def test_determinism_same_seed_same_edl(self):
        tokens = ["the", "money", "love", "money"]
        hashes = set()
        for _ in range(3):
            choices = choose(tokens, self.by_lemma, seed=7)
            hashes.add(build_edl("the money love money", choices,
                                 seed=7).hash())
        self.assertEqual(len(hashes), 1)


class LoadCandidatesForTest(unittest.TestCase):
    """targeted lookup (dec 18 2026 hang fix) must choose
    identically to the full-corpus load, incl. apostrophe alias."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_vocab_db(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_matches_full_load_choices(self):
        tokens = ["the", "dont", "money", "refrigerator", "don't"]
        full = choose(tokens, load_candidates(self.conn), seed=3)
        targeted = choose(tokens,
                          load_candidates_for(self.conn, tokens), seed=3)
        self.assertEqual(
            [c.candidate.word_id if c.candidate else None
             for c in full],
            [c.candidate.word_id if c.candidate else None
             for c in targeted])

    def test_only_requested_lemmas_loaded(self):
        by = load_candidates_for(self.conn, ["money"])
        self.assertEqual(set(by), {"money"})
        self.assertEqual(len(by["money"]), 2)

    def test_empty_tokens(self):
        self.assertEqual(load_candidates_for(self.conn, []), {})

    def test_shuffle_seeded_reproducible_and_varies(self):
        now = dbmod.now_iso()
        for i in range(100):
            self.conn.execute(
                "insert into word (id,phrase_id,stem_id,artist_id,"
                "start_s,end_s,text,lemma,duration_s,confidence,"
                "created_at) values (?,?,?,?,0,0.3,'money','money',"
                "0.3,0.9,?)",
                (f"w-money-{i}", "p-a1", "stem-a1", "a1", now))
        self.conn.commit()
        a = load_candidates_for(self.conn, ["money"], seed=7,
                                shuffle=True)["money"]
        b = load_candidates_for(self.conn, ["money"], seed=7,
                                shuffle=True)["money"]
        c = load_candidates_for(self.conn, ["money"], seed=8,
                                shuffle=True)["money"]
        self.assertEqual([x.word_id for x in a],
                         [x.word_id for x in b])
        self.assertNotEqual({x.word_id for x in a},
                            {x.word_id for x in c})
        self.assertLessEqual(len(a), 32)

    def test_say_indexes_ensure_idempotent(self):
        dbmod.ensure_say_indexes(self.conn)
        dbmod.ensure_say_indexes(self.conn)
        names = {r[0] for r in self.conn.execute(
            "select name from sqlite_master where type='index'")}
        self.assertIn("idx_word_phrase_start", names)
        self.assertIn("idx_word_lemma_bare", names)


class CoverageTest(unittest.TestCase):
    def test_counts(self):
        with tempfile.TemporaryDirectory() as d:
            stats = coverage_stats(make_vocab_db(Path(d)))
        self.assertEqual(stats["unique_words"], 4)
        self.assertEqual(stats["total_instances"], 6)
        self.assertEqual(stats["distribution"]["singletons"], 2)
        self.assertEqual(stats["artists"]["Alpha"]["unique_words"], 2)
        self.assertEqual(stats["artists"]["Alpha"]["exclusive_words"], 1)
        self.assertIn("refrigerator", stats["core_probe"]["missing"])
        self.assertNotIn("money", stats["core_probe"]["missing"])


if __name__ == "__main__":
    unittest.main()
