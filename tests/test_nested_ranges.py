"""Interval union must preserve footage without duplicating overlapping frames."""
import itertools
import random
import unittest

from stream_pick.clips import normalize_ranges
from stream_pick.review import pin_ranges


def cases():
    rng = random.Random(2201)
    yield [(1, 10), (2, 4)]
    yield [(1, 10), (2, 3), (5, 7)]
    yield [(1, 2), (2, 4)]
    yield [(1, 10), (1, 10)]
    for _ in range(500):
        yield [tuple(sorted(rng.sample(range(21), 2))) for _ in range(rng.randint(1, 9))]


def ticks(pairs):
    return [i for start, end in pairs for i in range(start, end)]


class NestedRanges(unittest.TestCase):
    def test_exact_coverage(self):
        for seq in cases():
            with self.subTest(seq=seq):
                result = normalize_ranges(seq, 20)
                self.assertEqual(ticks(result), sorted(set(ticks(seq))))
                self.assertEqual(normalize_ranges(result, 20), result)

    def test_order_and_overlap(self):
        for seq in itertools.permutations([(1, 10), (2, 4), (6, 11), (11, 12)]):
            self.assertEqual(normalize_ranges(seq, 12), [(1, 11), (11, 12)])

    def test_end_tolerance_and_invalid(self):
        self.assertEqual(normalize_ranges([], 12), [])
        self.assertEqual(normalize_ranges([(0, 12.05), (2.5, 4)], 12), [(0, 12)])
        for pair in [(-1, 2), (0, 0), (2, 1), (0, 12.052), (12, 12.01),
                     (1, float("nan")), (2, float("inf"))]:
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                normalize_ranges([(0, 12), pair], 12)

    def test_review_pin_inside_edit(self):
        original = [[1, 10]]
        self.assertEqual(pin_ranges([[5, ""]], 12, 1, 1, original), [(1, 10)])
        self.assertEqual(original, [[1, 10]])
