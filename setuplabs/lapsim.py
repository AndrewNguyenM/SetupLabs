"""A quasi-steady lap simulator: the fastest speed the tyres, brakes and engine allow.

The car is a point mass on two axles. That is enough to turn ride height, spring and brake
force changes into lap time. It has no roll, so it cannot judge anti-roll bars, dampers,
camber, toe or the differential, and the optimizer never proposes them.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.optimize import least_squares

from .aero import AeroMap
from .lap import G, Lap
from .track import Track


@dataclass(frozen=True)
class Car:
    """Everything is per kg of car, so no weight is needed. Heights are in mm."""

    front_share: float  # of the weight at rest, from the garage's corner weights
    front_height: float  # at rest
    rear_height: float
    front_sink: float  # mm per m/s² of load
    rear_sink: float
    power: float  # W/kg
    drag: float
    induced: float = 0.0
    brake_force: float = 20.0  # m/s² for a full pedal
    pedal: float = 1.0  # the hardest this driver presses
    grip: float = 1.6  # tyre friction in corners
    brake_grip: float = 1.5
    drive_grip: float = 1.4
    transfer: float = 0.18  # centre-of-gravity height / wheelbase. Assumed, not measured
    mass: float = 1.0  # with fuel, relative to the reference
    air: float = 1.0  # density, relative to the reference
    tyre_sink_share: float = 0.25  # part of the sink that is tyre, not spring. Assumed


@dataclass(frozen=True)
class Change:
    """A setup change relative to the baseline. All zeros means keep the setup."""

    front_height: float = 0.0  # mm
    rear_height: float = 0.0
    front_spring: float = 0.0  # +0.1 is 10% stiffer
    rear_spring: float = 0.0
    brake_force: float = 0.0  # +0.1 is 10% more force per pedal

    def apply(self, car: Car) -> Car:
        def sink(value, stiffer):
            tyre = car.tyre_sink_share
            return value * (tyre + (1 - tyre) / (1 + stiffer))

        return replace(
            car,
            front_height=car.front_height + self.front_height,
            rear_height=car.rear_height + self.rear_height,
            front_sink=sink(car.front_sink, self.front_spring),
            rear_sink=sink(car.rear_sink, self.rear_spring),
            brake_force=car.brake_force * (1 + self.brake_force),
        )

    @property
    def is_nothing(self) -> bool:
        return self == Change()


class AeroTable:
    """An aero map laid out on a ride-height grid, for fast lookup."""

    def __init__(self, front: np.ndarray, rear: np.ndarray, axes: tuple[np.ndarray, np.ndarray]):
        self.axes = axes
        self._both = RegularGridInterpolator(axes, np.stack([front, rear], axis=-1))

    @staticmethod
    def grid(aero: AeroMap, margin: float = 15.0, step: float = 2.5):
        low, high = aero.points.min(axis=0) - margin, aero.points.max(axis=0) + margin
        axes = tuple(np.arange(lo, hi + step, step) for lo, hi in zip(low, high, strict=True))
        points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 2)
        return axes, points

    @classmethod
    def from_map(cls, aero: AeroMap) -> AeroTable:
        axes, points = cls.grid(aero)
        shape = tuple(map(len, axes))
        lift = aero.predict(points)
        return cls(lift["front"][0].reshape(shape), lift["rear"][0].reshape(shape), axes)

    @classmethod
    def samples(cls, aero: AeroMap, n: int, seed: int = 0) -> list[AeroTable]:
        axes, points = cls.grid(aero)
        shape = tuple(map(len, axes))
        lift = aero.sample(points, n, seed)
        return [
            cls(f.reshape(shape), r.reshape(shape), axes)
            for f, r in zip(lift["front"], lift["rear"], strict=True)
        ]

    def lift(self, front: np.ndarray, rear: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        f = np.clip(front, self.axes[0][0], self.axes[0][-1])
        r = np.clip(rear, self.axes[1][0], self.axes[1][-1])
        both = self._both(np.stack([f, r], axis=-1))
        return both[..., 0], both[..., 1]


@dataclass(frozen=True)
class Result:
    lap_time: float
    v: np.ndarray
    front_height: np.ndarray
    rear_height: np.ndarray


_SPEEDS = np.linspace(8, 95, 59)


def ride(car: Car, aero: AeroTable, v: np.ndarray, bump: np.ndarray):
    """Ride heights and downforce at speed. Lower means more downforce, which means lower
    still, so this settles the loop by repetition. `bump` is vertical load above gravity."""
    down_f = down_r = np.zeros(np.broadcast(v, bump).shape)
    bump = car.mass * (bump + G) - G
    for _ in range(25):
        height_f = car.front_height - car.front_sink * (down_f + bump)
        height_r = car.rear_height - car.rear_sink * (down_r + bump)
        lift_f, lift_r = aero.lift(height_f, height_r)
        down_f = 0.5 * down_f + 0.5 * lift_f * car.air * v**2
        down_r = 0.5 * down_r + 0.5 * lift_r * car.air * v**2
    return height_f, height_r, down_f, down_r


def simulate(car: Car, aero: AeroTable, track: Track) -> Result:
    n, step = len(track.s), track.step
    v = _SPEEDS[None, :]
    bump = np.clip(track.dip[:, None] * v**2, -G * 0.9, 25)

    # Ride height responds to speed and bump only, so solve it once on a small grid.
    bumps = np.linspace(-G * 0.9, 25, 15)
    _, _, table_f, table_r = ride(car, aero, _SPEEDS[:, None], bumps[None, :])
    look = RegularGridInterpolator((_SPEEDS, bumps), np.stack([table_f, table_r], axis=-1))
    down = look(np.stack([np.broadcast_to(v, bump.shape), bump], axis=-1))

    share_f, share_r = car.front_share, 1 - car.front_share
    axle_f = np.maximum(G + bump + down[..., 0] / car.mass, 0.5)  # load per kg on that axle
    axle_r = np.maximum(G + bump + down[..., 1] / car.mass, 0.5)
    load = share_f * axle_f + share_r * axle_r
    # The axle that runs out of grip first sets the cornering limit.
    corner = car.grip * np.minimum(axle_f, axle_r)
    needed = track.curvature[:, None] * v**2

    over = needed > corner
    first = np.where(over.any(axis=1), over.argmax(axis=1), len(_SPEEDS))
    limit = np.full(n, _SPEEDS[-1])
    for i in np.flatnonzero(first < len(_SPEEDS)):
        j = first[i]
        if j == 0:
            limit[i] = _SPEEDS[0]
            continue
        a, b = (needed[i, j - 1] - corner[i, j - 1]), (needed[i, j] - corner[i, j])
        limit[i] = _SPEEDS[j - 1] + (_SPEEDS[j] - _SPEEDS[j - 1]) * a / (a - b)

    spare = np.sqrt(np.clip(1 - (needed / corner) ** 2, 0, 1))
    lift_total = (share_f * down[..., 0] + share_r * down[..., 1]) / v**2
    resist = (car.drag * car.air + car.induced * lift_total) / car.mass * v**2 + G * track.grade[
        :, None
    ]
    brake = (
        np.minimum(car.brake_grip * load * spare, car.brake_force * car.pedal / car.mass) + resist
    )
    # Rear-wheel drive: acceleration moves load to the rear, which adds grip.
    traction = car.drive_grip * share_r * axle_r / max(1 - car.drive_grip * car.transfer, 0.3)
    drive = np.minimum(traction * spare, car.power / car.mass / v) - resist

    speed = _passes(limit, drive, brake, step)
    after = np.roll(speed, -1)
    lap_time = float((2 * step / (speed + after)).sum())
    height_f, height_r, _, _ = ride(car, aero, speed, np.clip(track.dip * speed**2, -G * 0.9, 25))
    return Result(lap_time, speed, height_f, height_r)


def _passes(limit, drive, brake, step) -> np.ndarray:
    """Accelerates forwards and brakes backwards from the slowest corner, joining the lap up."""
    start = int(np.argmin(limit))
    limit = np.roll(limit, -start)
    drive, brake = (np.roll(a, -start, axis=0).tolist() for a in (drive, brake))
    out, n = limit.tolist(), len(limit)
    low, width, last = _SPEEDS[0], _SPEEDS[1] - _SPEEDS[0], len(_SPEEDS) - 2

    def move(speed, row):
        x = (speed - low) / width
        j = min(max(int(x), 0), last)
        accel = row[j] + (row[j + 1] - row[j]) * (x - j)
        return max(speed * speed + 2 * accel * step, low * low) ** 0.5

    for i in range(1, n):
        out[i] = min(out[i], move(out[i - 1], drive[i - 1]))
    after = out[0]
    for i in range(n - 1, 0, -1):
        after = out[i] = min(out[i], move(after, brake[i]))
    return np.roll(np.array(out), start)


def driven_speed(lap: Lap, track: Track) -> np.ndarray:
    """The real lap's speed at the simulator's points, stretched to the same length."""
    d = lap.distance()
    return np.interp(track.s, d * (track.s[-1] + track.step) / d[-1], lap.channel("Speed"))


def calibrate(car: Car, aero: AeroTable, track: Track, laps: list[Lap]) -> Car:
    """Adjusts grip and power until the simulator matches the laps given. Check the result on
    laps from another session with `lap_error`."""
    names = ("grip", "brake_grip", "drive_grip", "power")
    start = np.array([getattr(car, n) for n in names])
    real = np.mean([driven_speed(lap, track) for lap in laps], axis=0)
    real_time = np.mean([lap.lap_time for lap in laps])

    def miss(x):
        result = simulate(replace(car, **dict(zip(names, x * start, strict=True))), aero, track)
        lap_time = 30 * (result.lap_time - real_time)
        return np.append((result.v - real) / np.sqrt(len(real)), lap_time)

    fit = least_squares(miss, np.ones(4), bounds=(0.5, 1.8), diff_step=0.01, max_nfev=30)
    return replace(car, **dict(zip(names, (fit.x * start).tolist(), strict=True)))


def lap_error(car: Car, aero: AeroTable, track: Track, lap: Lap) -> tuple[float, float]:
    """(lap time error in s, typical speed error in m/s) against one real lap."""
    result = simulate(car, aero, track)
    speed = np.sqrt(np.mean((result.v - driven_speed(lap, track)) ** 2))
    return result.lap_time - lap.lap_time, float(speed)
