"""boundary extension tests (oz dec 12 2026): word tails extend until
energy decays instead of cutting at the whisper boundary; joins
crossfade; disabling restores the old cuts. synthetic audio only."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ransom_note import dsp
from ransom_note.edl import parse_edl, resolve
from ransom_note.render import render
from tests.test_render import SR, make_fixture


def tone(dur_s, amp=0.5, freq=440):
    t = np.arange(int(dur_s * SR)) / SR
    x = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.stack([x, x], axis=1)


class TestTailCut(unittest.TestCase):
    def test_decaying_tail_extends_then_cuts(self):
        # core 0-0.3s loud, tail decays exp over next 0.3s to silence
        core = tone(0.3)
        t = np.arange(int(0.3 * SR)) / SR
        tail = tone(0.3) * np.exp(-t / 0.015)[:, None].astype(np.float32)
        x = np.concatenate([core, tail, np.zeros((SR // 2, 2), np.float32)])
        cut = dsp.tail_cut_s(x, SR, 0.3, 0.3 + 0.120)
        # extends past the core (tail still audible) but cuts before
        # the 120ms cap once decayed below -40db
        self.assertGreater(cut, 0.32)
        self.assertLess(cut, 0.42)

    def test_hard_cut_tail_caps(self):
        # constant loudness past core end: never decays -> cap
        x = tone(1.0)
        cut = dsp.tail_cut_s(x, SR, 0.3, 0.42)
        self.assertAlmostEqual(cut, 0.42, places=6)

    def test_silent_tail_min_extension_only(self):
        # dec 13 2026 affricate guard: no cut in the first 50ms past
        # the core (a final-consonant closure dip must get its chance
        # to burst), so even a silent tail extends ~50ms, then cuts.
        x = np.concatenate([tone(0.3), np.zeros((SR // 2, 2), np.float32)])
        cut = dsp.tail_cut_s(x, SR, 0.3, 0.48)
        self.assertGreaterEqual(cut, 0.345)
        self.assertLessEqual(cut, 0.37)

    def test_affricate_closure_then_burst_not_cut(self):
        # oz dec 13 2026 "BI" bug: core ends inside /tʃ/ closure —
        # 40ms near-silence, then a frication burst decaying over
        # 80ms. old logic cut in the dip (floor or trough); the cut
        # must land after the burst, not before it.
        rng = np.random.default_rng(7)
        closure = np.zeros((int(0.04 * SR), 2), np.float32)
        t = np.arange(int(0.08 * SR)) / SR
        burst = (0.25 * rng.standard_normal((len(t), 2))
                 * np.exp(-t / 0.02)[:, None]).astype(np.float32)
        x = np.concatenate([tone(0.3), closure, burst,
                            np.zeros((SR // 2, 2), np.float32)])
        cut = dsp.tail_cut_s(x, SR, 0.3, 0.48)
        self.assertGreater(cut, 0.38)   # past closure+burst onset
        self.assertLess(cut, 0.48)

    def test_next_word_attack_cuts_at_trough(self):
        # core, decaying tail, then a loud next word at +90ms:
        # cut lands in the trough, not inside the next word
        core = tone(0.3)
        t = np.arange(int(0.09 * SR)) / SR
        tail = tone(0.09) * np.exp(-t / 0.02)[:, None].astype(np.float32)
        x = np.concatenate([core, tail, tone(0.3, freq=660)])
        cut = dsp.tail_cut_s(x, SR, 0.3, 0.42)
        self.assertGreater(cut, 0.32)
        self.assertLessEqual(cut, 0.395)

    def test_never_before_core_end(self):
        x = np.zeros((SR, 2), np.float32)
        self.assertEqual(dsp.tail_cut_s(x, SR, 0.3, 0.42), 0.3)


class TestOnsetCut(unittest.TestCase):
    def test_clipped_onset_extends_back(self):
        # energy already loud 30ms before core start, quiet before that
        x = np.concatenate([np.zeros((int(0.07 * SR), 2), np.float32),
                            tone(0.33)])
        cut = dsp.onset_cut_s(x, SR, 0.10, 0.06)
        self.assertLess(cut, 0.10)
        self.assertGreaterEqual(cut, 0.065)

    def test_quiet_preroll_no_extension(self):
        x = np.concatenate([np.zeros((int(0.1 * SR), 2), np.float32),
                            tone(0.3)])
        self.assertEqual(dsp.onset_cut_s(x, SR, 0.10, 0.06), 0.10)


class TestCrossfadeJoin(unittest.TestCase):
    def test_lengths_unchanged_energy_sane(self):
        a, b = tone(0.2), tone(0.2, freq=660)
        a2, b2 = dsp.apply_overlap_crossfade(a, b, int(0.05 * SR))
        self.assertEqual(len(a2), len(a))
        self.assertEqual(len(b2), len(b))
        # overlap region: combined power ~ one signal, not double/none
        n = int(0.05 * SR)
        joined = a2[-n:] + b2[:n]
        ratio = dsp.rms_db(joined) - dsp.rms_db(a[-n:])
        self.assertTrue(-3 < ratio < 3, ratio)
        # untouched outside overlap
        np.testing.assert_array_equal(a2[:-n], a[:-n])
        np.testing.assert_array_equal(b2[n:], b[n:])


class TestRenderBoundary(unittest.TestCase):
    """fixture word core 1.0-1.5s, handle 50ms, burst runs to 2.0s:
    tail never decays inside the window, so extension hits the cap;
    disabled, the old handle cut applies."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn, self.blobs = make_fixture(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def _render(self, boundary):
        edl = resolve(self.conn, parse_edl({
            "title": "t", "loudness_match": False,
            "boundary_extend": boundary,
            "events": [{"word_id": "w1", "gap_s": 0},
                       {"word_id": "w1", "gap_s": 0}]}))
        return render(edl, self.blobs)

    def test_extend_caps_and_reports(self):
        mix, rep = self._render(True)
        ev = rep["events"][0]
        self.assertAlmostEqual(ev["tail_extend_ms"], 180.0, delta=1)
        self.assertGreater(ev["cut_post_s"], 1.55)  # past old handle
        # core placement unchanged: second word at first core end
        self.assertAlmostEqual(rep["events"][1]["at_s"], 0.5, places=3)

    def test_disable_restores_old_cut(self):
        mix, rep = self._render(False)
        ev = rep["events"][0]
        self.assertEqual(ev["tail_extend_ms"], 0.0)
        self.assertLessEqual(ev["cut_post_s"], 1.55)

    def test_hash_differs(self):
        _, rep_on = self._render(True)
        _, rep_off = self._render(False)
        self.assertNotEqual(rep_on["edl_hash"], rep_off["edl_hash"])


if __name__ == "__main__":
    unittest.main()
