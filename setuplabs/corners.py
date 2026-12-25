"""Finds where on the lap time is lost, against the driver's own best through each corner.

The lap is cut at the fastest point between corners, so a corner owns its braking, its slowest
point and the run up to the next braking. A slow exit is then counted where it was caused.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from scipy.signal import find_peaks

from .lap import Lap, lap_position

MIN_LAPS = 3
SLOWER_KMH = 15  # how far speed must drop and recover to count as a corner of its own
POINT_M = 5.0


@dataclass(frozen=True)
class Corner:
    start: float  # share of the lap
    slowest: float
    end: float
    losses: list[float]  # seconds per lap against the quickest clean pass, never below 0
    speeds: list[float]  # each lap's lowest speed, in m/s
    wide: list[bool]  # laps with a wheel off the track here
    quickest: int  # the lap that sets the reference

    @property
    def typical(self) -> float:
        return float(np.median(self.losses))


@dataclass(frozen=True)
class LapLoss:
    corners: list[Corner]
    ideal: float  # the lap time if every corner went as well as its best pass


def find_losses(laps: list[Lap]) -> LapLoss | None:
    """None if there are too few laps to compare, or no corners to compare them in."""
    if len(laps) < MIN_LAPS:
        return None
    points = int(laps[0].distance()[-1] / POINT_M)
    grid = np.arange(points + 1) / points
    clock = np.array([time_at(lap, grid) for lap in laps])
    speed = np.array([_at(lap, grid, lap.channel("Speed")) for lap in laps])
    off = np.array([_at(lap, grid, (~lap.on_track()).astype(float)) > 0 for lap in laps])

    typical = np.median(speed, axis=0)
    slow = find_peaks(-typical, prominence=SLOWER_KMH / 3.6)[0]
    if not len(slow):
        return None
    cuts = [a + int(np.argmax(typical[a:b])) for a, b in pairwise(slow)]
    edges = [0, *cuts, points]
    corners, ideal = [], 0.0
    for a, at, b in zip(edges[:-1], slow, edges[1:], strict=True):
        times = clock[:, b] - clock[:, a]
        wide = off[:, a : b + 1].any(axis=1)
        # Running wide can be quicker without being a better corner.
        allowed = times if wide.all() else np.where(wide, np.inf, times)
        quickest = int(np.argmin(allowed))
        ideal += times[quickest]
        corners.append(
            Corner(
                start=float(grid[a]),
                slowest=float(grid[at]),
                end=float(grid[b]),
                losses=np.maximum(times - times[quickest], 0).tolist(),
                speeds=speed[:, a : b + 1].min(axis=1).tolist(),
                wide=wide.tolist(),
                quickest=quickest,
            )
        )
    return LapLoss(corners, float(ideal))


def time_at(lap: Lap, grid: np.ndarray) -> np.ndarray:
    """Seconds since the line at each share of the lap."""
    where = lap_position(lap)
    clock = np.arange(len(where)) / lap.rate
    # The first sample is already a little past the line.
    clock += where[0] * lap.distance()[-1] / max(lap.channel("Speed")[0], 5)
    return np.interp(grid, [0, *where, 1], [0, *np.minimum(clock, lap.lap_time), lap.lap_time])


def _at(lap: Lap, grid: np.ndarray, values: np.ndarray) -> np.ndarray:
    return np.interp(grid, lap_position(lap), values)
