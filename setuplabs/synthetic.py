"""A made-up car and track with a known answer, for testing the method.

None of these numbers describe a real iRacing car. Because the laps come from this
project's own simulator, recovering the answer shows that the code works, not that the
physics matches iRacing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .lap import G, Lap
from .lapsim import AeroTable, Car, Change, Result, ride, simulate
from .track import Track

CAR = Car(
    front_share=0.43, front_height=68, rear_height=90, front_sink=3.6, rear_sink=3.7,
    power=300, drag=5.5e-4, induced=0.12, brake_force=24, pedal=0.8,
    grip=1.55, brake_grip=1.5, drive_grip=1.35,
)  # fmt: skip
KEEP = Change()
SPRING = {"front": 2.3, "rear": 2.1}  # mm of deflection per m/s² of load


def lift(front, rear) -> tuple[np.ndarray, np.ndarray]:
    """The hidden aero map: a low front and a high rear make downforce, up to a stall."""
    f = 1.45e-3 * (1 - 1.6e-4 * (front - 32) ** 2 + 3e-3 * (rear - 60))
    r = 1.65e-3 * (1 - 0.9e-4 * (rear - 58) ** 2 - 2e-3 * (front - 40))
    return np.maximum(f, 2e-4), np.maximum(r, 2e-4)


def aero_table() -> AeroTable:
    axes = (np.arange(-20, 121, 2.5), np.arange(-10, 151, 2.5))
    return AeroTable(*lift(*np.meshgrid(*axes, indexing="ij")), axes)


def track(step: float = 5.0) -> Track:
    """About 5 km with slow, medium and fast corners, a compression and some hills."""
    s = np.arange(0, 5000, step)
    curvature = np.zeros_like(s)
    corners = [(600, 90, 1 / 35), (1150, 160, 1 / 120), (1500, 120, 1 / 70), (2300, 260, 1 / 230),
               (2700, 150, 1 / 95), (3150, 90, 1 / 45), (3900, 240, 1 / 190), (4350, 120, 1 / 60)]  # fmt: skip
    for centre, length, sharp in corners:
        curvature += sharp * np.exp(-((np.abs(s - centre) / (length / 2)) ** 4))
    dip = 1.2e-3 * np.exp(-(((s - 1900) / 60) ** 2)) - 0.9e-3 * np.exp(-(((s - 2060) / 60) ** 2))
    dip += 0.6e-3 * np.exp(-(((s - 4750) / 80) ** 2))
    return Track(s, curvature, dip, 0.03 * np.sin(2 * np.pi * s / s[-1]))


def lap(
    change: Change = KEEP, run_id: str = "run", number: int = 1, pace: float = 1.0,
    lap_noise: float = 0.0, seed: int = 0, car: Car = CAR,
) -> Lap:  # fmt: skip
    """One lap's telemetry, with sensor noise. `pace` below 1 is a driver leaving a margin."""
    rng = np.random.default_rng(seed)
    where, table = track(), aero_table()
    now = change.apply(car)
    slower = Car(
        **{**now.__dict__, "grip": now.grip * pace**2, "brake_grip": now.brake_grip * pace**2}
    )
    return telemetry(
        simulate(slower, table, where), now, where, table, rng, lap_noise, run_id, number
    )


def telemetry(
    result: Result, car: Car, where: Track, table: AeroTable, rng, lap_noise, run_id, number
):
    speed_after = np.append(result.v, result.v[0])
    t_at = np.concatenate([[0], np.cumsum(2 * where.step / (speed_after[1:] + speed_after[:-1]))])
    lap_time = t_at[-1]
    t = np.arange(0, lap_time, 1 / 60)
    s = np.interp(t, t_at, np.append(where.s, where.s[-1] + where.step))
    length = where.s[-1] + where.step

    def at(values):
        return np.interp(s, where.s, values, period=length)

    v = np.interp(t, t_at, speed_after)
    grade = at(where.grade)
    slope = np.gradient(v, t)
    ax = slope + G * grade
    bump = np.clip(at(where.dip) * v**2, -0.9 * G, 25)
    height_f, height_r, down_f, down_r = ride(car, table, v, bump)
    lift_total = (car.front_share * down_f + (1 - car.front_share) * down_r) / v**2
    tyre = ax + (car.drag + car.induced * lift_total) * v**2
    braking = tyre < -0.5
    brake = np.where(braking, np.minimum(-tyre / car.brake_force, 1), 0)
    limit = car.power / v
    throttle = np.where(braking, 0, np.clip(np.round(tyre / limit, 2), 0, 1))

    def noisy(values, sd):
        return values + rng.normal(0, sd, len(t))

    data = {
        "Speed": noisy(v, 0.02),
        "LapDistPct": s / length,
        "Brake": brake,
        "Throttle": np.where(throttle > 0.97, 1.0, throttle),
        "LatAccel": noisy(at(where.curvature) * v**2, 0.4),
        "LongAccel": noisy(ax, 0.3),
        "VertAccel": noisy(G + bump, 0.5),
        "Alt": 100 + np.cumsum(grade * v) / 60,
        "ABSActive": np.zeros(len(t), bool),
        "PositionType": np.full(len(t), 3),
    }
    for axle, sides, height, down in (
        ("front", ("LF", "RF"), height_f, down_f),
        ("rear", ("LR", "RR"), height_r, down_r),
    ):
        pitch = -0.2 if axle == "front" else 0.2
        deflection = SPRING[axle] * (G + bump + down) + pitch * ax
        for side in sides:
            data[f"{side}shockDefl"] = noisy(deflection, 0.8) / 1000
            data[f"{side}rideHeight"] = noisy(height, 1.0) / 1000
    return Lap(
        pd.DataFrame(data), lap_time=lap_time + rng.normal(0, lap_noise), car="Synthetic GT3",
        track="Synthetic circuit", lap_id=f"{run_id}#{number}", run_id=run_id, lap_number=number,
        clean=True, source="synthetic",
    )  # fmt: skip


def sweep(size: float = 12.0) -> list[Lap]:
    """The ride-height sweep from the plan: baseline, then each low/high mix, at 90% pace."""
    half = size / 2
    runs = {"base": (0, 0), "low-low": (-half, -half), "low-high": (-half, half),
            "high-low": (half, -half), "high-high": (half, half)}  # fmt: skip
    return [
        lap(Change(front_height=f, rear_height=r), name, i, pace=0.95, seed=10 * k + i)
        for k, (name, (f, r)) in enumerate(runs.items())
        for i in range(1, 3)
    ]
