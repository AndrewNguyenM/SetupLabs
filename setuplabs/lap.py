"""The common in-memory form of one lap, whatever file it came from.

Channel names and units are iRacing's own: speed in m/s, accelerations in m/s²,
shock deflection and ride height in metres, pedals from 0 to 1. The accelerometer
channels include gravity, so VertAccel reads about 9.81 at rest and LongAccel
already contains the slope of the road.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.ndimage import uniform_filter1d

G = 9.81
ON_TRACK = 3
REFERENCE_AIR = 1.17
REFERENCE_FUEL_L = 55.0

BASIC_CHANNELS = (
    "Speed",
    "LapDistPct",
    "Brake",
    "Throttle",
    "LatAccel",
    "LongAccel",
    "VertAccel",
)
SUSPENSION_CHANNELS = tuple(
    f"{corner}{kind}" for kind in ("shockDefl", "rideHeight") for corner in ("LF", "RF", "LR", "RR")
)


@dataclass
class Lap:
    data: pd.DataFrame
    lap_time: float
    car: str = ""
    track: str = ""
    lap_id: str = ""
    run_id: str = ""
    lap_number: int | None = None
    rate: float = 60.0
    clean: bool | None = None
    source: str = ""
    # What the lap was driven with and in. The defaults mean "unknown, assume no difference".
    setup_id: str = ""
    air: float = 1.0  # density relative to 1.17 kg/m³
    mass: float = 1.0  # car and fuel relative to the car with REFERENCE_FUEL_L on board
    wing: float | None = None  # rear wing angle in degrees
    front_share: float | None = None  # of the weight at rest
    springs: dict[str, float] = field(default_factory=dict)  # N/mm by axle
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        missing = [c for c in BASIC_CHANNELS if c not in self.data]
        if missing:
            raise ValueError(f"{self.source or 'lap'} is missing channels: {', '.join(missing)}")

    @property
    def has_suspension(self) -> bool:
        return all(c in self.data for c in SUSPENSION_CHANNELS)

    def channel(self, name: str, smooth_s: float = 0.0) -> np.ndarray:
        """A channel as floats, optionally averaged over a centred window in seconds."""
        values = self.data[name].to_numpy(dtype=float)
        window = round(smooth_s * self.rate) | 1
        return uniform_filter1d(values, window, mode="nearest") if window > 1 else values

    def axle(self, axle: str, kind: str, smooth_s: float = 0.0) -> np.ndarray:
        """Left/right mean in mm. The mean cancels body roll, and with it the anti-roll bar."""
        left, right = {"front": ("LF", "RF"), "rear": ("LR", "RR")}[axle]
        both = self.channel(left + kind, smooth_s) + self.channel(right + kind, smooth_s)
        return both / 2 * 1000

    def distance(self) -> np.ndarray:
        """Distance driven in metres, from integrating speed."""
        v = self.channel("Speed")
        return np.concatenate([[0.0], np.cumsum((v[1:] + v[:-1]) / 2)]) / self.rate

    def on_track(self) -> np.ndarray:
        if "PositionType" not in self.data:
            return np.ones(len(self.data), dtype=bool)
        return self.data["PositionType"].to_numpy() == ON_TRACK


def lap_position(lap: Lap) -> np.ndarray:
    """The share of the lap driven at each sample, never going backwards."""
    return np.maximum.accumulate(lap.channel("LapDistPct"))


def usable(laps: list[Lap], pace: float = 0.02, off_track: float = 0.02) -> list[Lap]:
    """Laps driven at full pace, with no pit visit: within `pace` of the run's quickest quarter.

    iRacing marks a sample as off track when a wheel runs a little wide, so a few such
    samples are allowed. Requiring none would throw away most real laps.
    """
    whole = [
        lap
        for lap in laps
        if (~lap.on_track()).mean() <= off_track
        and not ("OnPitRoad" in lap.data and lap.data["OnPitRoad"].any())
    ]
    if not whole:
        return []
    times = sorted(lap.lap_time for lap in whole)
    typical = times[len(times) // 4]
    return [lap for lap in whole if lap.lap_time <= typical * (1 + pace)]


def summarise(lap: Lap) -> dict:
    """The per-lap figures kept in the data tables."""
    v, brake = lap.channel("Speed"), lap.channel("Brake")
    out = {
        "samples": len(v),
        "distance_m": round(float(lap.distance()[-1]), 1),
        "top_speed_kmh": round(float(v.max() * 3.6), 1),
        "min_speed_kmh": round(float(v.min() * 3.6), 1),
        "peak_brake": round(float(brake.max()), 3),
        "full_throttle_share": round(float((lap.channel("Throttle") > 0.99).mean()), 3),
        "off_track_samples": int((~lap.on_track()).sum()),
    }
    if "ABSActive" in lap.data and (brake > 0.05).any():
        abs_on = lap.data["ABSActive"].to_numpy(dtype=bool)
        out["abs_share_of_braking"] = round(float(abs_on[brake > 0.05].mean()), 3)
    if lap.has_suspension:
        for axle in ("front", "rear"):
            height = lap.axle(axle, "rideHeight", 0.25)
            out[f"min_{axle}_ride_height_mm"] = round(float(height.min()), 1)
    return out
