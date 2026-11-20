"""
Scoring for silence detection. Pure functions on interval lists, no audio, no I/O.

Vocabulary (see docs/benchmarks/silence_detection_plan.md):
  keep : labelled spans the editor wants to survive (words, breaths, deliberate pauses)
  cuts : what a detector proposes to remove
  gap  : a maximal stretch outside every keep span; only gaps >= min_gap count as dead air

Everything is in seconds. A word that is clipped is the failure users hear, so it is counted
separately from, and weighted above, dead air that is merely left in.
"""
from __future__ import annotations

import math
import random
from typing import Iterable, Sequence

Interval = tuple[float, float]


def merge(intervals: Iterable[Interval]) -> list[Interval]:
    """Sort and join overlapping or touching intervals."""
    out: list[list[float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def complement(intervals: Iterable[Interval], total: float) -> list[Interval]:
    """The parts of [0, total] not covered by `intervals`."""
    gaps: list[Interval] = []
    pos = 0.0
    for a, b in merge(intervals):
        a, b = max(a, 0.0), min(b, total)
        if b <= a:
            continue
        if a > pos:
            gaps.append((pos, a))
        pos = max(pos, b)
    if pos < total:
        gaps.append((pos, total))
    return gaps


def _overlap(a: Interval, b: Interval) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _total_overlap(xs: Sequence[Interval], ys: Sequence[Interval]) -> float:
    """Seconds covered by both lists. Both must already be merged (disjoint)."""
    return sum(_overlap(x, y) for x in xs for y in ys)


def word_clip_events(cuts: Iterable[Interval], keep: Iterable[Interval], min_overlap: float = 0.030) -> int:
    """Number of (cut, speech run) pairs where the cut bites more than `min_overlap` s into speech.

    Touching labels are one continuous run of speech, so a cut through both is one event.
    """
    runs = merge(keep)
    return sum(1 for c in merge(cuts) for r in runs if _overlap(c, r) > min_overlap)


def speech_cut_fraction(cuts: Iterable[Interval], keep: Iterable[Interval]) -> float:
    """Fraction of labelled speech time that falls inside a cut."""
    runs = merge(keep)
    speech = sum(b - a for a, b in runs)
    return _total_overlap(merge(cuts), runs) / speech if speech else 0.0


def _gaps(keep: Iterable[Interval], total: float, min_gap: float) -> list[Interval]:
    return [(a, b) for a, b in complement(keep, total) if b - a >= min_gap]


def dead_air_removed(cuts: Iterable[Interval], keep: Iterable[Interval], total: float, min_gap: float):
    """Fraction of dead-air time (gaps >= min_gap) covered by a cut; None if the clip has no such gap."""
    gaps = _gaps(keep, total, min_gap)
    air = sum(b - a for a, b in gaps)
    if not air:
        return None
    return _total_overlap(merge(cuts), gaps) / air


def air_left_ms(cuts: Iterable[Interval], keep: Iterable[Interval], total: float, min_gap: float) -> list[float]:
    """Signed boundary error in ms, two values (start side, end side) per gap that received a cut.

    Positive: air left standing between the cut and the neighbouring speech.
    Negative: the cut ate into the neighbouring speech. Gaps nobody cut contribute nothing.
    """
    merged = merge(cuts)
    out: list[float] = []
    for g in _gaps(keep, total, min_gap):
        best = max(merged, key=lambda c: _overlap(c, g), default=None)
        if best is None or _overlap(best, g) <= 0:
            continue
        out.append((best[0] - g[0]) * 1000.0)
        out.append((g[1] - best[1]) * 1000.0)
    return out


def cost(cuts: Iterable[Interval], keep: Iterable[Interval], total: float, min_gap: float,
         clip_cost_ratio: float = 10.0) -> float:
    """Seconds-equivalent cost: dead air left standing + clip_cost_ratio x speech cut away.

    This is the cost model from the plan (c_clip / c_air). It is the quantity the oracle fixed
    threshold minimises, so the baseline is judged by the same yardstick as any new method.
    """
    runs, merged = merge(keep), merge(cuts)
    gaps = _gaps(runs, total, min_gap)
    air_left = sum(b - a for a, b in gaps) - _total_overlap(merged, gaps)
    speech_cut = _total_overlap(merged, runs)
    return air_left + clip_cost_ratio * speech_cut


def bootstrap_ci(values: Sequence, n_boot: int = 2000, seed: int = 0, alpha: float = 0.05):
    """(mean, lo, hi) of per-clip values, 95% percentile bootstrap. None/NaN values are dropped.

    With fewer than two usable clips there is no honest interval, so lo/hi are NaN rather than
    a misleadingly tight (v, v).
    """
    xs = [float(v) for v in values if v is not None and not math.isnan(float(v))]
    if not xs:
        return (math.nan, math.nan, math.nan)
    mean = sum(xs) / len(xs)
    if len(xs) < 2:
        return (mean, math.nan, math.nan)
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(xs, k=len(xs))) / len(xs) for _ in range(n_boot))
    lo = means[int((alpha / 2) * n_boot)]
    hi = means[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return (mean, lo, hi)
