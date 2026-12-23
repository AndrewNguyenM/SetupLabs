"""Asks what the tyres are being used for: how much grip braking leaves unused.

Cornering shows how much grip the tyres have at each speed. If hard straight-line braking
at the same speed reaches much less, there may be grip to spare. Comparing at the same speed
means downforce is the same in both, so this works without an aero map.

The ABS settles it. Tyres can have less grip forwards than sideways, so a gap alone proves
nothing: if the ABS is already working in a straight line, the tyres are at their limit.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .aero import fit_drag
from .lap import Lap

SMOOTH_S = 0.25
MIN_SAMPLES = 20
FAST = 140 / 3.6
REACHES_LIMIT = 0.05  # share of hard braking on the ABS that shows the driver finds the limit


@dataclass(frozen=True)
class Band:
    low_kmh: float
    high_kmh: float
    corner_grip: float  # m/s² the tyres gave sideways
    brake_grip: float | None  # m/s² the tyres gave in straight-line braking, drag removed

    @property
    def used(self) -> float | None:
        return None if self.brake_grip is None else self.brake_grip / self.corner_grip


@dataclass(frozen=True)
class BrakeReport:
    bands: list[Band]
    peak_pedal: float
    abs_share: float  # of the time on the brakes
    straight_abs_share: float  # of firm straight-line braking above 140 km/h
    decel_per_pedal: float | None  # m/s² from the tyres for a full pedal, before ABS
    pedal_for_full_grip: float | None  # may be above 1: the pedal cannot get there
    finding: str


def _signals(lap: Lap) -> dict[str, np.ndarray]:
    drag = fit_drag([lap])
    v = lap.channel("Speed", SMOOTH_S)
    abs_on = (
        lap.data["ABSActive"].to_numpy(bool) if "ABSActive" in lap.data else np.zeros(len(v), bool)
    )
    return {
        "v": v,
        "tyre_brake": -lap.channel("LongAccel", SMOOTH_S) - max(drag.drag, 0) * v**2,
        "lat": np.abs(lap.channel("LatAccel", SMOOTH_S)),
        "load": lap.channel("VertAccel", SMOOTH_S),
        "pedal": lap.channel("Brake", SMOOTH_S),
        "abs": abs_on,
        "ok": lap.on_track(),
    }


def brake_report(laps: list[Lap], band_ms: float = 5.0) -> BrakeReport:
    parts = [_signals(lap) for lap in laps]
    s = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    # Crests and dips change the tyre load, so leave them out of a grip comparison.
    level = s["ok"] & (np.abs(s["load"] - 9.81) < 2.5)
    braking = level & (s["pedal"] > 0.05) & (s["lat"] < 4)

    bands, needed = [], []
    for low in np.arange(20, 80, band_ms):
        here = level & (s["v"] >= low) & (s["v"] < low + band_ms)
        corner = here & (s["lat"] > 8)
        if corner.sum() < MIN_SAMPLES:
            continue
        corner_grip = float(np.quantile(s["lat"][corner], 0.95))
        stop = here & braking
        brake_grip = None
        if stop.sum() >= MIN_SAMPLES:
            brake_grip = float(np.quantile(s["tyre_brake"][stop], 0.95))
        bands.append(Band(low * 3.6, (low + band_ms) * 3.6, corner_grip, brake_grip))

    # Below the best bands the car was not at its limit, so there is nothing to compare with.
    best = max((b.corner_grip for b in bands), default=0)
    bands = [b for b in bands if b.corner_grip >= 0.75 * best]

    # Force per unit of pedal, from firm steady pressing with the ABS off.
    steady = np.abs(np.gradient(s["pedal"])) < 0.01
    firm = braking & steady & ~s["abs"] & (s["pedal"] > 0.25)
    per_pedal = None
    if firm.sum() >= MIN_SAMPLES:
        per_pedal = float(np.median(s["tyre_brake"][firm] / s["pedal"][firm]))
        fast = [b for b in bands if b.low_kmh >= FAST * 3.6]
        needed = [b.corner_grip / per_pedal for b in fast]

    hard = braking & (s["pedal"] > 0.25) & (s["v"] >= FAST)
    on_brakes = s["ok"] & (s["pedal"] > 0.05)
    report = {
        "bands": bands,
        "peak_pedal": float(max(lap.channel("Brake").max() for lap in laps)),
        "abs_share": float(s["abs"][on_brakes].mean()) if on_brakes.any() else 0.0,
        "straight_abs_share": float(s["abs"][hard].mean()) if hard.any() else 0.0,
        "decel_per_pedal": per_pedal,
        "pedal_for_full_grip": float(np.median(needed)) if needed else None,
    }
    return BrakeReport(**report, finding=_finding(**report))


def _finding(
    bands, peak_pedal, abs_share, straight_abs_share, decel_per_pedal, pedal_for_full_grip
) -> str:
    used = [b.used for b in bands if b.used is not None and b.low_kmh >= FAST * 3.6]
    if not used or pedal_for_full_grip is None:
        return "Not enough hard braking and cornering at the same speeds to judge the brakes."
    share = float(np.median(used))
    start = f"Braking reaches about {share:.0%} of the cornering grip."
    if share >= 0.92:
        return f"{start} The brakes are not holding the car back."
    if straight_abs_share > REACHES_LIMIT:
        return (
            f"{start} The ABS already works for {straight_abs_share:.0%} of hard straight-line "
            "braking, so the tyres are at their limit there and more brake force would not help much."
        )
    start += (
        f" The ABS works for {straight_abs_share:.0%} of hard straight-line braking, "
        "so there may be grip to spare."
    )
    if pedal_for_full_grip > 1:
        return f"{start} Even a full pedal would not reach it. Smaller master cylinders are worth testing."
    return (
        f"{start} Matching the cornering grip would take up to {pedal_for_full_grip:.0%} pedal and the "
        f"peak is {peak_pedal:.0%}. Try pressing harder until the ABS works, and test smaller master "
        "cylinders if that is hard to do."
    )
