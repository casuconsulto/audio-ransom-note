import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from shuffled_queue import interleave  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
