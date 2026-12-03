# Tests of gpubench.stats: the bound on K/H and the verdict rule.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bound on K/H against numbers worked out by hand: the t table, the
interval ends of rounded figures, Welch's degrees of freedom, the boot term
and the verdict rule."""
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.abspath(os.environ.get("T70_BENCH_LIB") or os.path.join(
    TREE, "overlay/system/usr/lib/t70pro/gpu-bench")))

from gpubench import stats  # noqa: E402


def exact(*fps):
    """Values without rounding: lo equals hi."""
    return [(float(f), float(f)) for f in fps]


def frame_ms(ms):
    """glmark2's printed frame time t as the interval it stands for."""
    return (1000.0 / (ms + 0.0005), 1000.0 / (ms - 0.0005))


class TTable(unittest.TestCase):
    def test_lookup_takes_the_largest_key_not_above_floor_df(self):
        self.assertEqual(stats.t95(1), 6.314)
        self.assertEqual(stats.t95(0.4), 6.314)       # below 1 counts as 1
        self.assertEqual(stats.t95(3.996), 2.353)     # floor 3
        self.assertEqual(stats.t95(4.0), 2.132)
        self.assertEqual(stats.t95(30.9), 1.697)
        self.assertEqual(stats.t95(35), 1.697)        # 30 is the largest key <= 35
        self.assertEqual(stats.t95(59.9), 1.684)
        self.assertEqual(stats.t95(120), 1.658)
        self.assertEqual(stats.t95(5000), 1.658)
        self.assertEqual(stats.t95(math.inf), 1.645)
        self.assertEqual(stats.t95(float("nan")), 6.314)


class Bound(unittest.TestCase):
    def test_equal_frame_times_pass_with_the_width_of_the_last_digit(self):
        h = [frame_ms(10.000)] * 3
        k = [frame_ms(10.000)] * 3
        b = stats.bound(h, k, margin=0.98, min_valid=3)
        # s2 = 0 on both sides: df = 3 + 3 - 2 = 4, t = 2.132, se = 0.
        self.assertEqual(b["df"], 4.0)
        self.assertEqual(b["t"], 2.132)
        self.assertEqual(b["se"], 0.0)
        self.assertAlmostEqual(b["ratio"], 1.0, places=12)
        # L = lo_K / hi_H = 9.9995 / 10.0005, U = hi_K / lo_H = 10.0005 / 9.9995.
        self.assertAlmostEqual(b["lower"], 9.9995 / 10.0005, places=12)
        self.assertAlmostEqual(b["upper"], 10.0005 / 9.9995, places=12)
        self.assertEqual(b["verdict"], stats.PASS)
        self.assertEqual(b["position"], stats.LEVEL)

    def test_one_digit_of_difference(self):
        b = stats.bound([frame_ms(10.000)] * 3, [frame_ms(10.001)] * 3)
        self.assertAlmostEqual(b["ratio"], 10.000 / 10.001, places=9)
        self.assertAlmostEqual(b["lower"], 9.9995 / 10.0015, places=12)
        self.assertAlmostEqual(b["upper"], 10.0005 / 10.0005, places=12)
        self.assertEqual(b["verdict"], stats.PASS)

    def test_whole_number_rates_carry_their_interval(self):
        # vkmark 60 fps stands for [60, 61): L = 60/61 = 0.98361 >= 0.98.
        b = stats.bound([(60.0, 61.0)] * 3, [(60.0, 61.0)] * 3)
        self.assertAlmostEqual(b["lower"], 60.0 / 61.0, places=12)
        self.assertAlmostEqual(b["upper"], 61.0 / 60.0, places=12)
        self.assertEqual(b["verdict"], stats.PASS)
        # 40 fps stands for [40, 41): L = 40/41 = 0.97561 < 0.98 and U > 0.98.
        b = stats.bound([(40.0, 41.0)] * 3, [(40.0, 41.0)] * 3)
        self.assertAlmostEqual(b["lower"], 40.0 / 41.0, places=12)
        self.assertEqual(b["verdict"], stats.UNDECIDED)

    def test_three_against_three_by_hand(self):
        h, k = exact(100, 102, 98), exact(97, 99, 95)
        b = stats.bound(h, k)
        m_h = (math.log(100) + math.log(102) + math.log(98)) / 3
        m_k = (math.log(97) + math.log(99) + math.log(95)) / 3
        s2_h = sum((math.log(v) - m_h) ** 2 for v in (100, 102, 98)) / 2
        s2_k = sum((math.log(v) - m_k) ** 2 for v in (97, 99, 95)) / 2
        a, c = s2_h / 3, s2_k / 3
        se = math.sqrt(a + c)
        df = (a + c) ** 2 / (a * a / 2 + c * c / 2)
        self.assertAlmostEqual(b["se"], se, places=12)
        self.assertAlmostEqual(b["df"], df, places=9)
        self.assertAlmostEqual(df, 3.99629, places=4)
        self.assertEqual(b["t"], 2.353)
        self.assertAlmostEqual(b["ratio"], math.exp(m_k - m_h), places=12)
        self.assertAlmostEqual(b["lower"], math.exp(m_k - m_h - 2.353 * se), places=12)
        self.assertAlmostEqual(b["upper"], math.exp(m_k - m_h + 2.353 * se), places=12)
        self.assertAlmostEqual(b["ratio"], 0.96999, places=4)
        self.assertAlmostEqual(b["lower"], 0.93286, places=4)
        self.assertAlmostEqual(b["upper"], 1.00860, places=4)
        self.assertEqual(b["verdict"], stats.UNDECIDED)
        self.assertEqual(b["position"], stats.LEVEL)

    def test_five_against_three_by_hand(self):
        h, k = exact(100, 101, 99, 100.5, 99.5), exact(96, 104, 99)
        b = stats.bound(h, k)
        # s2_H = 6.2504e-05, s2_K = 1.63023e-03; a = 1.25008e-05, b = 5.43409e-04;
        # df = 2.0925, floor 2: t = 2.920.
        self.assertAlmostEqual(b["df"], 2.09252, places=4)
        self.assertEqual(b["t"], 2.920)
        self.assertAlmostEqual(b["se"], 0.0235777, places=6)
        self.assertAlmostEqual(b["lower"], 0.92987, places=4)
        self.assertAlmostEqual(b["upper"], 1.06715, places=4)
        self.assertEqual(b["verdict"], stats.UNDECIDED)

    def test_clear_verdicts(self):
        h = exact(100.0, 100.2, 99.8, 100.1, 99.9)
        behind = exact(97.0, 97.2, 96.8, 97.1, 96.9)
        ahead = exact(105.0, 105.2, 104.8, 105.1, 104.9)
        b = stats.bound(h, behind)
        self.assertEqual(b["verdict"], stats.FAIL)
        self.assertEqual(b["position"], stats.BEHIND)
        b = stats.bound(h, ahead)
        self.assertEqual(b["verdict"], stats.PASS)
        self.assertEqual(b["position"], stats.AHEAD)

    def test_boot_term_widens_the_bound(self):
        h, k = exact(100, 100, 100), exact(100, 100, 100)
        delta = math.log(1.02)
        b = stats.bound(h, k, delta=delta)
        self.assertAlmostEqual(b["se"], delta, places=12)
        # The boot term alone: one degree of freedom.
        self.assertAlmostEqual(b["df"], 1.0, places=12)
        self.assertEqual(b["t"], 6.314)
        self.assertAlmostEqual(b["lower"], math.exp(-6.314 * delta), places=12)
        self.assertEqual(b["verdict"], stats.UNDECIDED)

    def test_boot_term_has_one_degree_of_freedom(self):
        # K is 3 % slower than H, but its only boot runs 2.5 % fast, and the
        # two boots of H differ by 0.5 %. Five values per side, 0.2 % apart.
        noise = (1.0, 1.002, 0.998, 1.001, 0.999)
        h = [frame_ms(round(4.0 * f, 3)) for f in noise]
        k = [frame_ms(round(4.0 / (0.97 * 1.025) * f, 3)) for f in noise]
        delta = 0.005
        b = stats.bound(h, k, delta=delta)
        sh, sk = stats.side(h), stats.side(k)
        a, c, d2 = sh["s2"] / 5, sk["s2"] / 5, delta * delta
        se = math.sqrt(a + c + d2)
        welch = (a + c) ** 2 / (a * a / 4 + c * c / 4)
        df = (a + c + d2) ** 2 / (a * a / 4 + c * c / 4 + d2 * d2)
        self.assertAlmostEqual(b["se"], se, places=12)
        self.assertAlmostEqual(b["df"], df, places=9)
        self.assertLess(df, 2.0)
        self.assertGreater(welch, 6.0)
        self.assertEqual(b["t"], 6.314)
        self.assertAlmostEqual(b["ratio"], 0.994, places=2)
        self.assertAlmostEqual(b["lower"], math.exp(b["d_lo"] - 6.314 * se), places=12)
        self.assertLess(b["lower"], 0.97)
        self.assertEqual(b["verdict"], stats.UNDECIDED)
        # With Welch's degrees of freedom of the values alone the same
        # numbers would pass: the boot term's single degree of freedom is
        # what holds the verdict back.
        welch_lower = math.exp(b["d_lo"] - stats.t95(welch) * se)
        self.assertGreaterEqual(welch_lower, 0.98)

    def test_too_few_values_give_a_ratio_but_no_bound(self):
        b = stats.bound(exact(100, 100), exact(90, 90, 90))
        self.assertAlmostEqual(b["ratio"], 0.9, places=12)
        self.assertIsNone(b["lower"])
        self.assertIsNone(b["verdict"])
        self.assertIsNone(b["position"])
        b = stats.bound([], exact(90))
        self.assertIsNone(b["ratio"])


class Helpers(unittest.TestCase):
    def test_geomean_interval_takes_ends_with_ends(self):
        lo, hi = stats.geomean_interval([(100.0, 101.0), (25.0, 26.0)])
        self.assertAlmostEqual(lo, math.sqrt(100.0 * 25.0), places=12)
        self.assertAlmostEqual(hi, math.sqrt(101.0 * 26.0), places=12)

    def test_side_and_median(self):
        s = stats.side(exact(100, 400, 200))
        self.assertAlmostEqual(s["m"], math.log(200.0), places=12)
        self.assertAlmostEqual(s["median"], 200.0, places=9)
        self.assertEqual(stats.median([3, 1, 2, 4]), 2.5)

    def test_boot_term(self):
        self.assertAlmostEqual(stats.boot_term(exact(100, 100, 100), exact(102, 102, 102)),
                               math.log(1.02), places=12)
        self.assertIsNone(stats.boot_term(exact(100, 100), exact(102, 102, 102)))

    def test_effect_shown_needs_the_whole_bound_outside(self):
        self.assertTrue(stats.effect_shown(1.02, 1.05, 0.01))
        self.assertTrue(stats.effect_shown(0.90, 0.985, 0.01))
        self.assertFalse(stats.effect_shown(0.995, 1.03, 0.01))
        self.assertFalse(stats.effect_shown(None, None, 0.01))

    def test_bad_interval_is_refused(self):
        with self.assertRaises(ValueError):
            stats.side([(0.0, 1.0)])
        with self.assertRaises(ValueError):
            stats.side([(2.0, 1.0)])


if __name__ == "__main__":
    unittest.main()
