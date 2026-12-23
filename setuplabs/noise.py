"""Lap-time noise, scoring, and the before/after test for a setup change."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats


@dataclass(frozen=True)
class Noise:
    sd: float  # lap-to-lap spread in seconds, after removing each run's trend
    laps: int

    def smallest_visible_gain(self, laps_each: int) -> float:
        """The gain a test with this many laps on each setup catches four times in five."""
        z = stats.norm.ppf(0.95) + stats.norm.ppf(0.80)
        return float(z * self.sd * np.sqrt(2 / laps_each))


def measure(runs: list[list[float]]) -> Noise:
    """Pools the scatter around a straight line through each run (fuel, tyres, learning)."""
    squares, freedom, laps = 0.0, 0, 0
    for times in runs:
        if len(times) < 3:
            continue
        x = np.arange(len(times))
        residual = np.asarray(times) - np.polyval(np.polyfit(x, times, 1), x)
        squares += float(residual @ residual)
        freedom += len(times) - 2
        laps += len(times)
    if freedom < 1:
        raise ValueError("measuring noise needs a run of at least 3 clean laps on one setup")
    return Noise(float(np.sqrt(squares / freedom)), laps)


def single_lap_score(times: list[float]) -> float:
    return float(min(times))


def race_score(times: list[float]) -> dict:
    """Average pace and how many seconds each extra lap costs."""
    slope = (
        float(np.polyfit(np.arange(len(times)), times, 1)[0]) if len(times) > 2 else float("nan")
    )
    return {"mean": float(np.mean(times)), "drop_off_per_lap": slope}


@dataclass(frozen=True)
class Comparison:
    gain: float  # seconds per lap; positive means the change was faster
    low: float
    high: float  # 90% interval

    @property
    def verdict(self) -> str:
        if self.low > 0:
            return "faster"
        return "slower" if self.high < 0 else "no clear difference"


def compare_runs(runs: list[tuple[str, list[float]]]) -> Comparison:
    """Compares 'baseline' and 'change' runs given in the order they were driven.

    A steady improvement by the driver across the session is fitted separately. That only
    works if the baseline is driven both before and after the change.
    """
    order = [kind for kind, _ in runs]
    if set(order) != {"baseline", "change"}:
        raise ValueError("runs must be labelled 'baseline' or 'change', with at least one of each")
    first, last = order.index("change"), len(order) - 1 - order[::-1].index("change")
    if "baseline" not in order[:first] or "baseline" not in order[last + 1 :]:
        raise ValueError(
            "drive the baseline before and after the change, or learning looks like gain"
        )
    y, changed, drift, within = [], [], [], []
    for kind, times in runs:
        for lap, t in enumerate(times):
            within.append(lap)
            drift.append(len(y))
            changed.append(kind == "change")
            y.append(t)
    x = np.column_stack([np.ones(len(y)), changed, drift, within]).astype(float)
    y = np.array(y)
    beta, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    freedom = len(y) - rank
    if rank < 4 or freedom < 3:
        raise ValueError("not enough laps to separate the change from driver improvement")
    residual = y - x @ beta
    error = np.sqrt(residual @ residual / freedom * np.linalg.inv(x.T @ x)[1, 1])
    half = stats.t.ppf(0.95, freedom) * error
    return Comparison(float(-beta[1]), float(-beta[1] - half), float(-beta[1] + half))
