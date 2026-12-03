# gpubench.stats: bounds on the ratio of two stacks' frame rates
# SPDX-License-Identifier: GPL-3.0-or-later
"""Interval statistics on log ratios, and the verdict rule.

A value is an interval [lo, hi] of frames per second, never a point: the
programs print rounded figures (glmark2 a frame time to 0.001 ms, vkmark a
whole number of frames per second), and the interval is everything the
printed figure can stand for. Every bound takes the worst ends of the
intervals, so two sides whose values are equal after rounding still give a
bound of some width, and a coarse figure can never make a verdict look
surer than the printed digits allow.

For one side with n values:

    x_i  = ln(sqrt(lo_i * hi_i))      the interval's middle on a log scale
    m    = mean(x)    m_lo = mean(ln lo)    m_hi = mean(ln hi)
    s2   = sample variance of x (n - 1 in the denominator)

For side K against side H, with a boot term delta (the difference of two
boots of H, which enters the standard error as a further source of spread):

    d    = m_K - m_H        d_lo = m_lo_K - m_hi_H     d_hi = m_hi_K - m_lo_H
    a    = s2_H / n_H       b    = s2_K / n_K           c  = delta^2
    se   = sqrt(a + b + c)
    df   = (a + b + c)^2 / (a^2 / (n_H - 1) + b^2 / (n_K - 1) + c^2 / 1), or
           n_H + n_K - 2 when a + b + c is 0 (Satterthwaite's degrees of
           freedom; without a boot term they are Welch's)
    t    = T95[largest key <= floor(df)], df below 1 counting as 1
    L    = exp(d_lo - t * se)     U = exp(d_hi + t * se)     ratio = exp(d)

The boot term is one difference of two boots: as an estimate of the spread
between boots it has a single degree of freedom, and it enters df as such.
A boot term that dominates the standard error therefore takes t towards
6.314, so one lucky boot of K cannot carry a PASS that the spread between
boots does not support.

PASS when L >= margin, FAIL when U < margin, UNDECIDED otherwise. L and U
are one-sided 95 % bounds of K/H. A PASS therefore says that K reaches at
least margin times H's rate (0.98: K at most 2 % slower), not that K is at
least as fast. Fewer than min_valid values on a side give no bound and no
verdict.
"""
import math

# One-sided 95 % points of Student's t distribution by degrees of freedom.
# A df between two keys takes the smaller key, whose t is the larger: the
# bound is never narrower than the table allows. Infinite df is the normal
# distribution's 1.645.
T95 = {1: 6.314, 2: 2.920, 3: 2.353, 4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895,
       8: 1.860, 9: 1.833, 10: 1.812, 11: 1.796, 12: 1.782, 13: 1.771, 14: 1.761,
       15: 1.753, 16: 1.746, 17: 1.740, 18: 1.734, 19: 1.729, 20: 1.725, 21: 1.721,
       22: 1.717, 23: 1.714, 24: 1.711, 25: 1.708, 26: 1.706, 27: 1.703, 28: 1.701,
       29: 1.699, 30: 1.697, 40: 1.684, 60: 1.671, 120: 1.658, math.inf: 1.645}

PASS = "PASS"
FAIL = "FAIL"
UNDECIDED = "UNDECIDED"
VOID = "VOID"

AHEAD = "ahead"
BEHIND = "behind"
LEVEL = "level"


def t95(df):
    """The one-sided 95 % t value for df degrees of freedom."""
    if df is None or df != df:
        df = 1
    key = math.floor(df) if math.isfinite(df) else math.inf
    key = max(key, 1)
    return T95[max(k for k in T95 if k <= key)]


def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs)


def median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def check_interval(value):
    """(lo, hi) as floats; ValueError when it is no usable interval."""
    lo, hi = float(value[0]), float(value[1])
    if not (lo > 0 and hi >= lo and math.isfinite(hi)):
        raise ValueError("not an interval of frame rates: [%r, %r]" % (lo, hi))
    return lo, hi


def middle(value):
    """The geometric middle of an interval: sqrt(lo * hi)."""
    lo, hi = check_interval(value)
    return math.sqrt(lo * hi)


def geomean_interval(values):
    """The geometric mean of intervals, ends with ends: (lo, hi).

    A suite's value for one repetition is this over its scenes; the lower
    end is the geometric mean of the lower ends, so it stays a value every
    scene's printed figure allows.
    """
    values = [check_interval(v) for v in values]
    if not values:
        raise ValueError("no values")
    return (math.exp(mean(math.log(lo) for lo, _ in values)),
            math.exp(mean(math.log(hi) for _, hi in values)))


def side(values):
    """The summary of one side: {"n", "m", "m_lo", "m_hi", "s2", "median"}.

    median is the median of the intervals' middles, in frames per second.
    """
    values = [check_interval(v) for v in values]
    n = len(values)
    if n == 0:
        return {"n": 0, "m": None, "m_lo": None, "m_hi": None, "s2": None, "median": None}
    x = [0.5 * (math.log(lo) + math.log(hi)) for lo, hi in values]
    m = mean(x)
    s2 = sum((xi - m) ** 2 for xi in x) / (n - 1) if n > 1 else 0.0
    return {"n": n, "m": m,
            "m_lo": mean(math.log(lo) for lo, _ in values),
            "m_hi": mean(math.log(hi) for _, hi in values),
            "s2": s2, "median": median(math.exp(xi) for xi in x)}


def position(lower, upper):
    """The word beside a bound: ahead (L > 1), behind (U < 1) or level."""
    if lower is None or upper is None:
        return None
    if lower > 1:
        return AHEAD
    if upper < 1:
        return BEHIND
    return LEVEL


def verdict(lower, upper, margin):
    """PASS when L >= margin, FAIL when U < margin, else UNDECIDED."""
    if lower is None or upper is None:
        return None
    if lower >= margin:
        return PASS
    if upper < margin:
        return FAIL
    return UNDECIDED


def bound(h_values, k_values, delta=0.0, margin=0.98, min_valid=3):
    """K against H: {"n_h", "n_k", "median_h", "median_k", "ratio", "lower",
    "upper", "verdict", "position", "d", "d_lo", "d_hi", "se", "df", "t",
    "delta"}.

    ratio is exp(d) whenever both sides have a value; lower, upper, verdict
    and position need min_valid values on each side and are None
    otherwise. delta is the boot term in log units (0 without one).
    """
    h, k = side(h_values), side(k_values)
    out = {"n_h": h["n"], "n_k": k["n"], "median_h": h["median"], "median_k": k["median"],
           "ratio": None, "lower": None, "upper": None, "verdict": None, "position": None,
           "d": None, "d_lo": None, "d_hi": None, "se": None, "df": None, "t": None,
           "delta": delta or 0.0}
    if h["n"] == 0 or k["n"] == 0:
        return out
    d = k["m"] - h["m"]
    out["d"] = d
    out["ratio"] = math.exp(d)
    out["d_lo"] = k["m_lo"] - h["m_hi"]
    out["d_hi"] = k["m_hi"] - h["m_lo"]
    if h["n"] < min_valid or k["n"] < min_valid:
        return out
    a = h["s2"] / h["n"]
    b = k["s2"] / k["n"]
    delta = delta or 0.0
    c = delta * delta
    se = math.sqrt(a + b + c)
    if a + b + c > 0:
        df = (a + b + c) ** 2 / (a * a / (h["n"] - 1) + b * b / (k["n"] - 1) + c * c)
    else:
        df = float(h["n"] + k["n"] - 2)
    t = t95(df)
    lower = math.exp(out["d_lo"] - t * se)
    upper = math.exp(out["d_hi"] + t * se)
    out.update(se=se, df=df, t=t, lower=lower, upper=upper,
               verdict=verdict(lower, upper, margin), position=position(lower, upper))
    return out


def boot_term(first_values, second_values, min_valid=3):
    """The boot term: m(second) - m(first) of the same values measured in
    two boots of one stack. None when a side has fewer than min_valid
    values: there is then no term, and a verdict that would need it is
    provisional."""
    first, second = side(first_values), side(second_values)
    if first["n"] < min_valid or second["n"] < min_valid:
        return None
    return second["m"] - first["m"]


def effect_shown(lower, upper, effect_min):
    """True when a within ratio's bounds lie wholly outside [1 - e, 1 + e]
    on one side: the two settings measurably differ."""
    if lower is None or upper is None:
        return False
    return lower > 1 + effect_min or upper < 1 - effect_min


def percent(log_value):
    """A difference in log units as a percentage: (exp(x) - 1) * 100."""
    return (math.exp(log_value) - 1.0) * 100.0
