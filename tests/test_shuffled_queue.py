import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from shuffled_queue import (  # noqa: E402
    ACQUIRE_BACKOFF_S, BACKOFF_S, backoff_s, classify_acquire_error,
    interleave, pick_section_raw)


def items(spec):
    return [{"artist": a, "title": f"{a}-{n}"}
            for a, count in spec.items() for n in range(count)]


class TestInterleave(unittest.TestCase):
    def test_all_items_preserved(self):
        src = items({"exurb1a": 87, "vsauce": 4, "filthy frank": 10})
        out = interleave(src, seed=1)
        self.assertEqual(Counter(i["title"] for i in out),
                         Counter(i["title"] for i in src))

    def test_seeded_deterministic(self):
        src = items({"a": 20, "b": 5, "c": 5})
        self.assertEqual([i["title"] for i in interleave(src, 7)],
                         [i["title"] for i in interleave(src, 7)])

    def test_no_consecutive_same_source_while_alternatives_exist(self):
        out = interleave(items({"exurb1a": 87, "vsauce": 4, "jontron": 4,
                                "filthy frank": 10, "biafra": 30}), seed=3)
        for prev, cur in zip(out, out[1:]):
            if prev["artist"] == cur["artist"]:
                # only acceptable once a single source remains
                idx = out.index(cur)
                self.assertEqual(len({i["artist"] for i in out[idx:]}), 1)

    def test_big_source_not_dominant_early(self):
        out = interleave(items({"exurb1a": 87, "vsauce": 4, "jontron": 4,
                                "veritasium": 4, "filthy frank": 10}), seed=5)
        first30 = Counter(i["artist"] for i in out[:30])
        # proportional would be ~24 exurb1a of 30; sqrt weighting far less
        self.assertLess(first30["exurb1a"], 18)
        self.assertGreaterEqual(len(first30), 4)


class TestAcquireClassification(unittest.TestCase):
    def test_age_gate_is_permanent_not_wall(self):
        # dec 15 probe: h3h3 vape nation; old "sign in to confirm" marker
        # lumped this in with the bot wall
        err = "error: [youtube] dkm8hteeh6m: sign in to confirm your age."
        self.assertEqual(classify_acquire_error(err), "permanent")

    def test_bot_wall_is_wall(self):
        err = "error: sign in to confirm you're not a bot"
        self.assertEqual(classify_acquire_error(err), "wall")
        self.assertEqual(classify_acquire_error("http error 403: forbidden"),
                         "wall")

    def test_private_and_removed_are_permanent(self):
        self.assertEqual(classify_acquire_error("error: private video"),
                         "permanent")
        self.assertEqual(classify_acquire_error("error: video unavailable"),
                         "permanent")

    def test_unknown_is_fail(self):
        self.assertEqual(classify_acquire_error("error: unable to download"),
                         "fail")

    def test_pick_section_raw_skips_truncated_mp3(self):
        # dec 19 2026: watts full.mp3 truncated at 1387s, webm complete
        mp3, webm = Path("x.full.mp3"), Path("x.full.webm")
        self.assertEqual(
            pick_section_raw([(mp3, 1387.0), (webm, 3863.0)], 3600), webm)
        self.assertEqual(
            pick_section_raw([(mp3, 3863.0), (webm, 3863.0)], 3600), mp3)
        self.assertIsNone(pick_section_raw([(mp3, 1387.0)], 3600))
        self.assertIsNone(pick_section_raw([(mp3, None)], 3600))

    def test_backoff_escalates_and_caps(self):
        self.assertEqual([backoff_s(BACKOFF_S, n) for n in (1, 2, 3, 9)],
                         [1800, 7200, 21600, 21600])
        self.assertEqual(backoff_s(ACQUIRE_BACKOFF_S, 1), 600)


if __name__ == "__main__":
    unittest.main()
