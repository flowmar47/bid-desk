"""Proportions with Wilson score intervals, interpolated percentiles and the rule of three. No significance tests."""

import math
from dataclasses import dataclass

from bidesk.contracts.evals import Proportion

Z_95 = 1.959964


def wilson(num: int, den: int, z: float = Z_95) -> Proportion:
    """Wilson score interval without continuity correction. Bounds are None when den is 0.

    At 0/n and n/n the outer bound is exactly 0 or 1; the formula reaches it only up to rounding.
    """
    if not 0 <= num <= den:
        raise ValueError(f"a proportion needs 0 <= num <= den, got {num}/{den}")
    if den == 0:
        return Proportion(num=0, den=0, wilson_lo=None, wilson_hi=None)
    share = num / den
    z_squared = z * z
    scale = 1 + z_squared / den
    center = (share + z_squared / (2 * den)) / scale
    half_width = z * math.sqrt(share * (1 - share) / den + z_squared / (4 * den * den)) / scale
    lower = 0.0 if num == 0 else center - half_width
    upper = 1.0 if num == den else center + half_width
    return Proportion(num=num, den=den, wilson_lo=lower, wilson_hi=upper)


def percentile(values: list[float], q: float) -> float | None:
    """The q-th percentile, q in [0, 100], interpolated linearly between closest ranks. None for no values."""
    if not 0 <= q <= 100:
        raise ValueError(f"percentile q is on a 0-100 scale, got {q}")
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def rule_of_three_upper(n: int) -> float | None:
    """Approximate 95% upper bound on an event rate after zero events in n trials. None when n is 0."""
    if n < 0:
        raise ValueError(f"trial count must not be negative, got {n}")
    return 3 / n if n else None


@dataclass
class Tally:
    """Counts hits over trials and reports them as a Wilson proportion."""

    num: int = 0
    den: int = 0

    def add(self, hit: bool) -> None:
        self.num += int(hit)
        self.den += 1

    def add_counts(self, num: int, den: int) -> None:
        self.num += num
        self.den += den

    def proportion(self) -> Proportion:
        return wilson(self.num, self.den)
