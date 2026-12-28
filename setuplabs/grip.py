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
TURNING = 4  # m/s² sideways, above which the car is no longer going straight
REACHES_LIMIT = 0.5  # share of hard stops that must reach the ABS before the car turns in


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
    stops_on_abs: float  # share of hard stops where the ABS worked before the car turned in
    pedal_at_abs: float | None  # pedal pressed when it did
    decel_per_pedal: float | None  # m/s² from the tyres for a full pedal, before ABS
    pedal_for_full_grip: float | None  # may be above 1: the pedal cannot get there
    finding: str


@dataclass(frozen=True)
class Stop:
    """One hard stop, from above 160 km/h. `start` and `end` are samples of the lap."""

    start: int
    end: int
    entry_speed: float  # m/s
    peak_pedal: float
    abs_before_turn: bool  # the ABS worked while the car was still going straight


def _signals(lap: Lap) -> dict[str, np.ndarray]:
    drag = fit_drag([lap])
    s = _pedal_signals(lap)
    s["tyre_brake"] = -lap.channel("LongAccel", SMOOTH_S) - max(drag.drag, 0) * s["v"] ** 2
    s["load"] = lap.channel("VertAccel", SMOOTH_S)
    s["ok"] = lap.on_track()
    return s


def _pedal_signals(lap: Lap) -> dict[str, np.ndarray]:
    v = lap.channel("Speed", SMOOTH_S)
    abs_on = (
        lap.data["ABSActive"].to_numpy(bool) if "ABSActive" in lap.data else np.zeros(len(v), bool)
    )
    return {
        "v": v,
        "lat": np.abs(lap.channel("LatAccel", SMOOTH_S)),
        "pedal": lap.channel("Brake", SMOOTH_S),
        "abs": abs_on,
    }


def hard_stops(lap: Lap) -> list[Stop]:
    return _hard_stops(_pedal_signals(lap))


def brake_report(laps: list[Lap], band_ms: float = 5.0) -> BrakeReport:
    parts = [_signals(lap) for lap in laps]
    s = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    # Crests and dips change the tyre load, so leave them out of a grip comparison.
    level = s["ok"] & (np.abs(s["load"] - 9.81) < 2.5)
    braking = level & (s["pedal"] > 0.05) & (s["lat"] < TURNING)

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

    reached = braking & s["abs"] & (s["pedal"] > 0.25)
    stops = [stop.abs_before_turn for part in parts for stop in _hard_stops(part)]
    on_brakes = s["ok"] & (s["pedal"] > 0.05)
    report = {
        "bands": bands,
        "peak_pedal": float(max(lap.channel("Brake").max() for lap in laps)),
        "abs_share": float(s["abs"][on_brakes].mean()) if on_brakes.any() else 0.0,
        "stops_on_abs": float(np.mean(stops)) if stops else 0.0,
        "pedal_at_abs": float(np.median(s["pedal"][reached]))
        if reached.sum() >= MIN_SAMPLES
        else None,
        "decel_per_pedal": per_pedal,
        "pedal_for_full_grip": float(np.median(needed)) if needed else None,
    }
    return BrakeReport(**report, finding=_finding(**report))


def _hard_stops(s: dict) -> list[Stop]:
    on = np.concatenate([[False], s["pedal"] > 0.1, [False]])
    edges = np.flatnonzero(np.diff(on.astype(int))).reshape(-1, 2)
    out = []
    for start, end in edges:
        peak = float(s["pedal"][start:end].max())
        if s["v"][start] < 160 / 3.6 or peak < 0.3:
            continue
        straight = s["lat"][start:end] < TURNING
        hit = bool((s["abs"][start:end] & straight).any())
        out.append(Stop(int(start), int(end), float(s["v"][start]), peak, hit))
    return out


def _finding(
    bands, peak_pedal, abs_share, stops_on_abs, pedal_at_abs, decel_per_pedal, pedal_for_full_grip
) -> str:
    used = [b.used for b in bands if b.used is not None and b.low_kmh >= FAST * 3.6]
    if not used or pedal_for_full_grip is None:
        return "Not enough hard braking and cornering at the same speeds to judge the brakes."
    share = float(np.median(used))
    start = f"Braking reaches about {share:.0%} of the cornering grip."
    if stops_on_abs >= REACHES_LIMIT:
        return (
            f"{start} The ABS already works in {stops_on_abs:.0%} of hard stops before the car turns "
            "in, so the tyres are at their limit there and more brake force would not help much."
        )
    if share >= 0.92:
        return f"{start} The brakes are not holding the car back."
    start += (
        f" The ABS works in {stops_on_abs:.0%} of hard stops before the car turns in, "
        "so there may be grip to spare."
    )
    if pedal_at_abs is not None and pedal_at_abs < 0.9:
        return (
            f"{start} When it does work, the pedal is at about {pedal_at_abs:.0%}, so the brakes are "
            "strong enough. Pressing to that point sooner is the first thing to try. Smaller master "
            "cylinders would only make the pedal lighter."
        )
    if pedal_for_full_grip > 1:
        return f"{start} Even a full pedal would not reach it. Smaller master cylinders are worth testing."
    return (
        f"{start} Matching the cornering grip would take up to {pedal_for_full_grip:.0%} pedal and the "
        f"peak is {peak_pedal:.0%}. Try pressing harder until the ABS works, and test smaller master "
        "cylinders if that is hard to do."
    )
