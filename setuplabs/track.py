"""The track as the car feels it, measured from the laps driven on it."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .lap import G, Lap


@dataclass(frozen=True)
class Track:
    s: np.ndarray  # metres from the line, evenly spaced
    curvature: np.ndarray  # 1/m, always positive
    dip: np.ndarray  # 1/m: extra vertical load is dip * v². Compressions, crests and banking
    grade: np.ndarray  # rise over run

    @property
    def step(self) -> float:
        return float(self.s[1] - self.s[0])


def from_lap(lap: Lap, step: float = 5.0, smooth_s: float = 0.35) -> Track:
    """Curvature comes from the accelerometer, so the part of a corner that banking carries
    is already taken off, at the speed this lap was driven. Vertical load is kept from the
    start: leaving it out is what broke the reference project at Daytona.
    """
    d = lap.distance()
    grid = np.arange(0, d[-1], step)
    v = np.maximum(lap.channel("Speed", smooth_s), 5)

    def resample(values):
        return np.interp(grid, d, values)

    if "Alt" in lap.data:
        alt = lap.channel("Alt", 1.0)
        grade = np.gradient(alt, np.maximum(d, np.arange(len(d)) * 1e-6))
    else:
        # LongAccel contains gravity's pull along the road and dv/dt does not.
        grade = (
            lap.channel("LongAccel", 1.0) - np.gradient(lap.channel("Speed", 1.0)) * lap.rate
        ) / G
    return Track(
        s=grid,
        curvature=resample(np.abs(lap.channel("LatAccel", smooth_s)) / v**2),
        dip=resample((lap.channel("VertAccel", smooth_s) - G) / v**2),
        grade=resample(np.clip(grade, -0.25, 0.25)),
    )


def from_laps(laps: list[Lap], most: int = 12) -> Track:
    """The typical track over the quicker half of the laps, up to `most` of them.

    One lap's line and mistakes end up in its curvature: on real laps, the choice of lap alone
    moved the simulated lap time by more than a second. The median leaves them out.
    """
    quick = sorted(laps, key=lambda lap: lap.lap_time)[: min((len(laps) + 1) // 2, most)]
    found = [from_lap(lap) for lap in quick]
    first = found[0]
    if len(found) == 1:
        return first
    share = first.s / (first.s[-1] + first.step)

    def typical(name):
        rows = [np.interp(share, t.s / (t.s[-1] + t.step), getattr(t, name)) for t in found]
        return np.median(rows, axis=0)

    return Track(first.s, typical("curvature"), typical("dip"), typical("grade"))
