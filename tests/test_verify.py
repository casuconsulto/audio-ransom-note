"""tests: phoneme verification (docs/phoneme-verification.md).

synthetic streams plant bleed/truncation/mislabel; the dec 21 proof
sentence regression runs on the recorded phoneme stream fixture
(no model, no audio). real-corpus checks (Tommy Wright III mislabel,
clear Glorb) are integration tests: they assert against stored
verification rows and skip when the corpus db / a verification run
is absent.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ransom_note.blobs import BlobStore
from ransom_note.db import init_db, now_iso
from ransom_note.ids import new_ulid
from ransom_note.verify import (Observed, WordInput, align_words,
                                calibration_sample, review_queue, sweep,
                                verify_stem)

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "proof_sentence.json"


def obs(seq, start=0.0, step=0.1, conf=0.9):
    return [Observed(ipa=p, start_s=start + i * step,
                     end_s=start + (i + 1) * step, conf=conf)
            for i, p in enumerate(seq)]


def word(text, pron, start, end, prons=None):
    return WordInput(id=text + str(start), text=text, start_s=start,
                     end_s=end,
                     pronunciations=prons or [tuple(pron.split())])


class TestSyntheticFlags(unittest.TestCase):
    def test_clean_word_ok(self):
        [r] = align_words([word("moon", "m u n", 0.0, 0.3)],
                          obs("m u n".split()))
        self.assertEqual(r.flag, "ok")
        self.assertEqual(r.score, 1.0)

    def test_planted_tail_bleed(self):
        # neighbour syllable spliced onto the cut (moon lick shape)
        [r] = align_words([word("moon", "m u n", 0.0, 0.6)],
                          obs("m u n l ɪ k".split()))
        self.assertEqual(r.flag, "bleed-tail")
        self.assertEqual(r.tail_bleed, ("l", "ɪ", "k"))
        self.assertEqual(r.core_score, 1.0)

    def test_planted_lead_bleed(self):
        [r] = align_words([word("the", "ð ə", 0.0, 0.5)],
                          obs("m ɪ ŋ ð ə".split()))
        self.assertEqual(r.flag, "bleed-lead")
        self.assertEqual(r.lead_bleed, ("m", "ɪ", "ŋ"))

    def test_planted_truncation(self):
        # initial chunk clipped, rest recognizable (philosopher shape)
        [r] = align_words(
            [word("philosopher", "f ə l ɑ s ə f ə", 0.0, 0.6)],
            obs("l ɑ s ə f ə".split()))
        self.assertEqual(r.flag, "truncated")
        self.assertEqual(r.missing, ("f", "ə"))

    def test_planted_final_truncation(self):
        [r] = align_words([word("bitch", "b ɪ tʃ", 0.0, 0.2)],
                          obs("b ɪ".split()))
        self.assertIn(r.flag, ("truncated", "mismatch"))
        self.assertNotEqual(r.flag, "ok")
        self.assertIn("tʃ", r.missing)

    def test_mislabel_mismatch(self):
        # slice contains other speech entirely (Tommy shape)
        [r] = align_words([word("bitch", "b ɪ tʃ", 0.0, 0.4)],
                          obs("m æ dʒ ɪ k".split()))
        self.assertEqual(r.flag, "mismatch")

    def test_unverifiable_no_pronunciation(self):
        w = WordInput(id="x", text="zzqx", start_s=0.0, end_s=0.3,
                      pronunciations=[])
        [r] = align_words([w], obs("z ɪ k".split()))
        self.assertEqual(r.flag, "unverifiable")
        self.assertIsNone(r.score)
        self.assertEqual(r.observed, ("z", "ɪ", "k"))  # mirror still fills

    def test_bleed_from_neighbour_span(self):
        # stem shape: next word's phonemes start inside this word's
        # stored span (stored end overextends) -> tail bleed, even
        # though alignment assigns them to the neighbour
        words = [word("moon", "m u n", 0.0, 0.55),
                 word("light", "l aɪ t", 0.3, 0.6)]
        results = align_words(words, obs("m u n l aɪ t".split()))
        self.assertEqual(results[0].flag, "bleed-tail")
        self.assertIn("l", results[0].tail_bleed)


class TestAlignment(unittest.TestCase):
    def test_each_phoneme_assigned_at_most_once(self):
        words = [word("the", "ð ə", 0.0, 0.5),
                 word("moon", "m u n", 0.5, 1.1),
                 word("light", "l aɪ t", 1.1, 1.4)]
        stream = obs("m ɪ ŋ ð ə m u n l ɪ k l aɪ t".split(), step=0.1)
        results = align_words(words, stream)
        consumed = [i for r in results for i in r.consumed_obs]
        self.assertEqual(len(consumed), len(set(consumed)))

    def test_prior_prevents_phrase_drift(self):
        # same word occurs again far later, cleaner; alignment must
        # stay at the stored span, not drift to the prettier match
        words = [word("moon", "m u n", 0.0, 0.3),
                 word("light", "l aɪ t", 0.3, 0.6)]
        stream = (obs("m u x".split(), start=0.0)
                  + obs("l aɪ t".split(), start=0.3)
                  + obs("m u n".split(), start=5.0))
        results = align_words(words, stream)
        self.assertLess(results[0].aligned_start_s, 1.0)
        self.assertEqual(results[0].observed[:2], ("m", "u"))

    def test_empty_layer_fallback_keeps_valid_pronunciation(self):
        # observed stream nowhere near the stored span: every start is
        # filtered, the layer empties, fallback must not crash with
        # pi=None (Aretha "Think", dec 22 sung sample)
        [r] = align_words([word("moon", "m u n", 0.0, 0.3)],
                          obs("m u n".split(), start=5.0))
        self.assertIn(r.flag, ("mismatch", "unverifiable"))
        self.assertEqual(r.chosen_pronunciation, 0)
        self.assertEqual(r.expected, ("m", "u", "n"))

    def test_closest_of_n_recorded(self):
        w = word("read", None, 0.0, 0.3,
                 prons=[("r", "i", "d"), ("r", "ɛ", "d")])
        [r] = align_words([w], obs("r ɛ d".split()))
        self.assertEqual(r.n_pronunciations, 2)
        self.assertEqual(r.chosen_pronunciation, 1)
        self.assertEqual(r.expected, ("r", "ɛ", "d"))
        self.assertEqual(r.flag, "ok")


class TestProofRegression(unittest.TestCase):
    """dec 21 2026 proof sentence, recorded phoneme stream."""

    @classmethod
    def setUpClass(cls):
        fx = json.loads(FIXTURE.read_text())
        words = [WordInput(id=str(i), text=w["text"],
                           start_s=w["start_s"], end_s=w["end_s"],
                           pronunciations=[tuple(w["expected"])])
                 for i, w in enumerate(fx["words"])]
        stream = [Observed(**o) for o in fx["observed"]]
        cls.results = align_words(words, stream)
        cls.by_text = {}
        for r in cls.results:
            cls.by_text.setdefault(r.text, []).append(r)

    def test_moon_bleed_tail(self):
        self.assertEqual(self.by_text["moon"][0].flag, "bleed-tail")
        self.assertEqual(self.by_text["moon"][0].tail_bleed,
                         ("l", "ɪ", "k"))

    def test_first_the_bleed_lead(self):
        self.assertEqual(self.by_text["the"][0].flag, "bleed-lead")
        self.assertEqual(self.by_text["the"][0].lead_bleed,
                         ("m", "ɪ", "ŋ"))

    def test_philosopher_truncated(self):
        self.assertEqual(self.by_text["philosopher"][0].flag, "truncated")

    def test_clean_words_ok(self):
        for text in ("whispered", "under", "rickety"):
            self.assertEqual(self.by_text[text][0].flag, "ok", text)

    def test_purple_never_ok(self):
        self.assertIn(self.by_text["purple"][0].flag,
                      ("mismatch", "sung-suspect"))


# ---------------------------------------------------------------------------
# storage / sweep / review with a fake adapter (no model)
# ---------------------------------------------------------------------------

class FakeLexicon:
    PRONS = {"moon": [("m", "u", "n")], "light": [("l", "aɪ", "t")],
             "bitch": [("b", "ɪ", "tʃ")]}

    def lookup(self, text):
        return self.PRONS.get(text.lower(), [])


def make_corpus(d: Path, stems):
    """stems: list of (artist, title, [(text, start, end)], phoneme_seq)"""
    conn = init_db(d / "t.db")
    blobs = BlobStore(d / "blobs")
    stem_ids = []
    for artist, title, words, _seq in stems:
        artist_id, song_id, stem_id = new_ulid(), new_ulid(), new_ulid()
        conn.execute("insert into artist values (?,?,?,?,?,?,?)",
                     (artist_id, artist, "[]", "own", None, now_iso(), "t"))
        conn.execute(
            "insert into song (id,artist_id,title,external_id,rights_class,"
            "created_at,source) values (?,?,?,?,?,?,?)",
            (song_id, artist_id, title, f"yt:{title}", "own", now_iso(), "t"))
        sha, _dest, _ = blobs.put_bytes(f"audio-{title}".encode(), "mp3")
        conn.execute("insert into blob values (?,?,?,?)",
                     (sha, "mp3", 10, now_iso()))
        conn.execute(
            "insert into stem values (?,?,?,?,?,?,?,?,?,?,?)",
            (stem_id, song_id, "vocal", sha, 16000, 1, 2.0,
             json.dumps({"method": "none"}), 0.0, now_iso(), "t"))
        phrase_id = new_ulid()
        conn.execute(
            "insert into phrase (id,stem_id,song_id,artist_id,start_s,end_s,"
            "text,created_at,source) values (?,?,?,?,?,?,?,?,?)",
            (phrase_id, stem_id, song_id, artist_id, 0.0, 2.0,
             " ".join(w[0] for w in words), now_iso(), "t"))
        for text, start, end in words:
            conn.execute(
                "insert into word (id,phrase_id,stem_id,artist_id,start_s,"
                "end_s,text,lemma,created_at,source) "
                "values (?,?,?,?,?,?,?,?,?,?)",
                (new_ulid(), phrase_id, stem_id, artist_id, start, end,
                 text, text, now_iso(), "t"))
        stem_ids.append(stem_id)
    conn.commit()
    return conn, blobs, stem_ids


def fake_adapter(seq_by_title):
    def adapter(path):
        # blob content is b"audio-<title>"; recover title from bytes
        title = Path(path).read_bytes().decode().removeprefix("audio-")
        seq = seq_by_title[title]
        if isinstance(seq, Exception):
            raise seq
        return {"model": "fake", "model_sha256": "f" * 64,
                "phonemes": [{"ipa": p, "start_ms": i * 100,
                              "end_ms": (i + 1) * 100, "conf": 0.9}
                             for i, p in enumerate(seq)]}
    return adapter


class TestStorageAndSweep(unittest.TestCase):
    STEMS = [("A", "clean", [("moon", 0.0, 0.3), ("light", 0.3, 0.6)],
              "m u n l aɪ t".split()),
             ("B", "bleedy", [("moon", 0.0, 0.6)],
              "m u n l ɪ k".split())]

    def test_verify_stem_stores_and_mirrors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            conn, blobs, stem_ids = make_corpus(d, self.STEMS)
            adapter = fake_adapter({t: s for _, t, _, s in self.STEMS})
            stats = verify_stem(conn, stem_ids[1], blobs, adapter,
                                FakeLexicon())
            self.assertEqual(stats["flags"], {"bleed-tail": 1})
            row = conn.execute(
                "select flag, expected_phonemes, observed_phonemes, "
                "tail_bleed from word_verification").fetchone()
            self.assertEqual(tuple(row),
                             ("bleed-tail", "m u n", "m u n l ɪ k", "l ɪ k"))
            mirror = conn.execute("select w.phonemes from word w join "
                              "word_verification v on v.word_id=w.id").fetchone()[0]
            self.assertEqual(mirror, "m u n l ɪ k")
            # boundaries untouched (flag-only)
            span = conn.execute(
                "select w.start_s, w.end_s from word w join "
                "word_verification v on v.word_id=w.id").fetchone()
            self.assertEqual(tuple(span), (0.0, 0.6))

    def test_sweep_resumable_and_failure_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            conn, blobs, _ = make_corpus(d, self.STEMS)
            bad = fake_adapter({"clean": RuntimeError("model exploded"),
                                "bleedy": self.STEMS[1][3]})
            result = sweep(conn, blobs, bad, FakeLexicon(),
                           log=lambda *a: None)
            self.assertEqual((result["done"], result["failed"]), (1, 1))
            # rerun with a working adapter: done stem skips, failed retries
            good = fake_adapter({t: s for _, t, _, s in self.STEMS})
            result = sweep(conn, blobs, good, FakeLexicon(),
                           log=lambda *a: None)
            self.assertEqual((result["done"], result["skipped"],
                              result["failed"]), (1, 1, 0))
            stages = dict(conn.execute(
                "select song_external_id, status from ingest_stage "
                "where stage='verify'").fetchall())
            self.assertEqual(stages, {"yt:clean": "done",
                                      "yt:bleedy": "done"})

    def test_review_queue_and_calibration(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            conn, blobs, _ = make_corpus(d, self.STEMS)
            adapter = fake_adapter({t: s for _, t, _, s in self.STEMS})
            sweep(conn, blobs, adapter, FakeLexicon(), log=lambda *a: None)
            rows = review_queue(conn, flag="bleed-tail")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["text"], "moon")
            self.assertEqual(rows[0]["expected_phonemes"], "m u n")
            self.assertEqual(review_queue(conn, word="light")[0]["flag"],
                             "ok")
            cal = calibration_sample(conn, blobs, d / "cal", per_flag=5,
                                     render_cuts=False)
            self.assertEqual(cal["by_flag"], {"bleed-tail": 1, "ok": 2})
            manifest = json.loads((d / "cal" / "manifest.json").read_text())
            self.assertTrue(all(m["label"] == "" for m in manifest))

    def test_ingest_verify_stage_skip_if_done(self):
        from ransom_note.ingest import Ingest
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            conn, blobs, stem_ids = make_corpus(d, self.STEMS[:1])
            conn.close()
            adapter = fake_adapter({"clean": self.STEMS[0][3]})
            ing = Ingest(d / "t.db", d / "blobs", d / "work",
                         verify_adapter=adapter, lexicon=FakeLexicon())
            entry = {"external_id": "yt:clean"}
            detail = ing.run_stage("yt:clean", "verify",
                                   lambda: ing.verify(entry), force=False)
            self.assertEqual(detail["flags"], {"ok": 2})
            again = ing.run_stage("yt:clean", "verify",
                                  lambda: ing.verify(entry), force=False)
            self.assertEqual(again, {})  # skipped


class TestRealCorpusIntegration(unittest.TestCase):
    """known mislabel vs clear instances, from stored verification.
    skips unless the corpus db exists and those stems were verified."""

    def test_tommy_mislabel_flags_glorb_clear_does_not(self):
        db = ROOT / "ransom.db"
        if not db.exists() or os.environ.get("RANSOM_VERIFY_INTEGRATION") != "1":
            self.skipTest("set RANSOM_VERIFY_INTEGRATION=1 with corpus db")
        import sqlite3
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        tommy = conn.execute(
            "select v.flag, v.score from word_verification v "
            "join word w on w.id=v.word_id join artist a on a.id=w.artist_id "
            "where a.name='Tommy Wright III' and lower(w.lemma)='bitch' "
            "and abs(w.start_s-46.84)<0.05").fetchone()
        if tommy is None:
            self.skipTest("Tommy stem not verified yet")
        self.assertEqual(tommy["flag"], "mismatch")
        glorb = conn.execute(
            "select v.flag, count(*) c from word_verification v "
            "join word w on w.id=v.word_id join artist a on a.id=w.artist_id "
            "where a.name='Glorb' and lower(w.lemma)='bitch' "
            "and w.confidence>=0.9 and w.duration_s between 0.3 and 0.45 "
            "group by v.flag").fetchall()
        if not glorb:
            self.skipTest("Glorb stems not verified yet")
        flags = {r["flag"]: r["c"] for r in glorb}
        self.assertGreater(flags.get("ok", 0), flags.get("mismatch", 0))


if __name__ == "__main__":
    unittest.main()
