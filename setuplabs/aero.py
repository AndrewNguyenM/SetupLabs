"""Rebuilds the car's downforce map from how far its springs are squashed.

A spring's deflection is proportional to the load on it. Vertical acceleration changes
that load by a known amount, so it calibrates the spring: once we know how many mm one
m/s² of load is worth, the deflection left over after gravity, bumps and braking is
downforce. No spring rate or car weight is needed, and downforce comes out in m/s² of
extra load per kg carried by that axle.

This assumes springs are linear in the range used. A car sitting on its bump rubbers
breaks that, and `AxleFit.nonlinearity` is the warning sign.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel

from .lap import G, Lap

SMOOTH_S = 0.5  # long enough to remove kerbs and damper movement
AXLES = ("front", "rear")


@dataclass(frozen=True)
class AxleFit:
    mm_per_load: float  # spring deflection per m/s² of vertical load
    mm_per_load_error: float
    mm_per_accel: float  # deflection from braking and acceleration
    offsets: dict[str, float]  # deflection at zero load, one per run
    residual_mm: float
    nonlinearity: float  # mean misfit in mm where the spring is squashed the most
    downforce_g: float  # downforce at 250 km/h as a share of the axle's weight


@dataclass(frozen=True)
class DragFit:
    power: float  # W per kg at full throttle, averaged over the gears
    drag: float  # drag deceleration = (drag + induced * lift) * v²
    induced: float
    r2: float


def _signals(lap: Lap) -> dict[str, np.ndarray]:
    out = {
        "v": lap.channel("Speed", SMOOTH_S),
        "ax": lap.channel("LongAccel", SMOOTH_S),
        "ay": lap.channel("LatAccel", SMOOTH_S),
        "az": lap.channel("VertAccel", SMOOTH_S),
        "throttle": lap.channel("Throttle", SMOOTH_S),
        "brake": lap.channel("Brake", SMOOTH_S),
        "ok": lap.on_track(),
    }
    if lap.has_suspension:
        for axle in AXLES:
            out[f"defl_{axle}"] = lap.axle(axle, "shockDefl", SMOOTH_S)
            out[f"rh_{axle}"] = lap.axle(axle, "rideHeight", SMOOTH_S)
    return out


def _steady(s: dict, max_lat: float = 4.0) -> np.ndarray:
    return s["ok"] & (np.abs(s["ay"]) < max_lat) & (s["v"] > 15)


def _run_key(lap: Lap) -> str:
    return lap.run_id or lap.lap_id


def fit_axle(laps: list[Lap], axle: str) -> AxleFit:
    """Splits deflection into gravity and bumps, braking, and downforce.

    Each run gets its own offset, because a ride-height sweep moves the spring perches.
    Downforce is allowed to change with ride height here too: a bump lowers the car, which
    adds downforce, and ignoring that makes the springs look softer than they are.
    """
    runs = sorted({_run_key(lap) for lap in laps})
    signals = [_signals(lap) for lap in laps]
    keeps = [_steady(s) for s in signals]
    y = np.concatenate([s[f"defl_{axle}"][k] for s, k in zip(signals, keeps, strict=True)])

    def stack(name):
        return np.concatenate([s[name][k] for s, k in zip(signals, keeps, strict=True)])

    v2, front, rear = stack("v") ** 2, stack("rh_front"), stack("rh_rear")
    front, rear = front - front.mean(), rear - rear.mean()
    shape = [np.ones(len(y)), front, rear]
    if len(runs) >= 4:  # only a sweep has enough variety for a curved map
        shape += [front**2, rear**2, front * rear]
    owner = np.concatenate(
        [np.full(k.sum(), _run_key(lap)) for lap, k in zip(laps, keeps, strict=True)]
    )
    x = np.column_stack(
        [
            stack("az"),
            stack("ax"),
            *[(owner == r).astype(float) for r in runs],
            *[v2 * c for c in shape],
        ]
    )
    scale = np.abs(x).max(axis=0)
    beta = np.linalg.lstsq(x / scale, y, rcond=None)[0] / scale
    residual = y - x @ beta
    lift = x[:, 2 + len(runs) :] @ beta[2 + len(runs) :] / v2 / beta[0]
    # Neighbouring samples are nearly the same reading, so count one per smoothing window.
    independent = max(len(y) / (SMOOTH_S * laps[0].rate) - x.shape[1], 1)
    inverse = np.linalg.pinv((x / scale).T @ (x / scale) / len(y))
    error = np.sqrt(residual.var() * inverse[0, 0] / independent) / scale[0]
    # Noise in the accelerometer biases the slope low, by about 4% on the synthetic car.
    error = np.hypot(error, 0.04 * beta[0])
    deepest = y >= np.quantile(y, 0.97)
    return AxleFit(
        mm_per_load=float(beta[0]),
        mm_per_load_error=float(error),
        mm_per_accel=float(beta[1]),
        offsets={r: float(beta[2 + i]) for i, r in enumerate(runs)},
        residual_mm=float(residual.std()),
        nonlinearity=float(residual[deepest].mean()),
        downforce_g=float(np.median(lift[v2 > 40**2]) * (250 / 3.6) ** 2 / G)
        if (v2 > 40**2).any()
        else float("nan"),
    )


def downforce(lap: Lap, axle: str, fit: AxleFit) -> np.ndarray:
    """Downforce on one axle for every sample, in m/s² (N per kg carried by that axle)."""
    s = _signals(lap)
    offset = fit.offsets[_run_key(lap)]
    spring = s[f"defl_{axle}"] - offset - fit.mm_per_accel * s["ax"]
    return spring / fit.mm_per_load - s["az"]


def collect(laps: list[Lap], fits: dict[str, AxleFit], min_speed: float = 40.0) -> dict:
    """Ride heights and lift coefficients (downforce / v²) from the steady, fast samples.

    Braking is left out: it does cover more ride heights, but there the answer rests on the
    small correction for pitch rather than on the springs.
    """
    rows = []
    for lap in laps:
        s = _signals(lap)
        keep = _steady(s) & (s["v"] > min_speed) & (s["brake"] < 0.01)
        lift = [downforce(lap, a, fits[a])[keep] / s["v"][keep] ** 2 for a in AXLES]
        rows.append(np.column_stack([s["rh_front"][keep], s["rh_rear"][keep], *lift]))
    data = np.vstack(rows)
    # An error in the spring calibration scales the whole map by the same factor. The car's
    # weight does not add to it, because the offset was fitted to the same springs.
    tilt = {a: fits[a].mm_per_load_error / abs(fits[a].mm_per_load) for a in AXLES}
    return {"rh": data[:, :2], "front": data[:, 2], "rear": data[:, 3], "scale_error": tilt}


def independent_spread(rh: np.ndarray) -> float:
    """How far (mm, 5th to 95th percentile) front and rear heights moved independently.

    On normal laps both ends rise and fall together, so the points lie on a line and this
    is small, even when each height on its own covers a wide range.
    """
    centred = rh - rh.mean(axis=0)
    narrow = np.linalg.svd(centred, full_matrices=False)[2][1]
    along = centred @ narrow
    return float(np.quantile(along, 0.95) - np.quantile(along, 0.05))


class AeroMap:
    """Front and rear lift coefficient against both ride heights, with uncertainty."""

    CELL_MM = 1.5
    MAX_DISTANCE_MM = 4.0

    def __init__(self, samples: dict):
        self.scale_error = samples["scale_error"]
        self.spread = independent_spread(samples["rh"])
        cells = np.round(samples["rh"] / self.CELL_MM).astype(int)
        _, where, count = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
        where = where.ravel()
        use = count >= 5
        if use.sum() < 5:
            raise ValueError("too few steady high-speed samples to build an aero map")

        def mean(values):
            return (np.bincount(where, values) / count)[use]

        self.points = np.column_stack([mean(samples["rh"][:, i]) for i in (0, 1)])
        self._gps, self._scale = {}, {}
        for axle in AXLES:
            y = mean(samples[axle])
            var = mean(samples[axle] ** 2) - y**2
            level = y.mean()
            # One smoothing window is one independent reading.
            noise = np.maximum(var, 0) / np.maximum(count[use] / 30, 1) / level**2 + 1e-5
            kernel = ConstantKernel(0.01, (1e-4, 1)) * RBF([20, 20], (6, 200)) + WhiteKernel(
                1e-4, (1e-7, 1e-1)
            )
            gp = GaussianProcessRegressor(
                kernel, alpha=noise, n_restarts_optimizer=2, random_state=0
            )
            gp.fit(self.points, y / level - 1)
            self._gps[axle], self._scale[axle] = gp, level

    def predict(self, rh: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """Mean and standard deviation of each axle's lift coefficient."""
        out = {}
        for axle in AXLES:
            mean, sd = self._gps[axle].predict(np.atleast_2d(rh), return_std=True)
            mean = (mean + 1) * self._scale[axle]
            sd = np.hypot(sd * self._scale[axle], mean * self.scale_error[axle])
            out[axle] = (mean, sd)
        return out

    def sample(self, rh: np.ndarray, n: int, seed: int = 0) -> dict[str, np.ndarray]:
        """n whole maps that all agree with the data, shape (n, len(rh)). Used to see how much
        a predicted gain depends on the parts of the map we are unsure of."""
        out, tilt = {}, np.random.default_rng(seed)
        for i, axle in enumerate(AXLES):
            draws = self._gps[axle].sample_y(np.atleast_2d(rh), n, random_state=seed + i).T
            out[axle] = (draws + 1) * self._scale[axle]
            out[axle] *= 1 + tilt.normal(0, self.scale_error[axle], (n, 1))
        return out

    def supported(self, rh: np.ndarray) -> np.ndarray:
        """True where a real measurement was taken close by."""
        gap = np.linalg.norm(np.atleast_2d(rh)[:, None] - self.points[None], axis=2)
        return gap.min(axis=1) <= self.MAX_DISTANCE_MM


def fit_ride_height(laps: list[Lap], fits: dict[str, AxleFit], axle: str) -> tuple[float, dict]:
    """How many mm the car sinks per m/s² of load, and each run's ride height at rest."""
    runs = sorted({_run_key(lap) for lap in laps})
    x, y = [], []
    for lap in laps:
        s = _signals(lap)
        keep = _steady(s)
        load = downforce(lap, axle, fits[axle]) + s["az"] - G
        run = np.zeros((keep.sum(), len(runs)))
        run[:, runs.index(_run_key(lap))] = 1
        x.append(np.hstack([-load[keep, None], s["ax"][keep, None], run]))
        y.append(s[f"rh_{axle}"][keep])
    beta, *_ = np.linalg.lstsq(np.vstack(x), np.concatenate(y), rcond=None)
    return float(beta[0]), {r: float(beta[2 + i]) for i, r in enumerate(runs)}


def fit_drag(laps: list[Lap], lift: list[np.ndarray] | None = None) -> DragFit:
    """Power and drag from full-throttle acceleration: ax = power / v - drag * v².

    `lift` is the car's total lift coefficient for each sample of each lap. With it, drag is
    allowed to grow with downforce, which only a ride-height sweep can show.
    """
    x, y = [], []
    for i, lap in enumerate(laps):
        s = _signals(lap)
        keep = _steady(s) & (s["throttle"] > 0.99) & (s["brake"] < 0.01) & (s["v"] > 35)
        v = s["v"][keep]
        cols = [1 / v, -(v**2)]
        if lift is not None:
            cols.append(-(v**2) * lift[i][keep])
        x.append(np.column_stack(cols))
        y.append(s["ax"][keep])
    x, y = np.vstack(x), np.concatenate(y)
    if len(y) < 200:
        raise ValueError("too little full-throttle running to measure drag")
    scale = np.abs(x).max(axis=0)
    beta = np.linalg.lstsq(x / scale, y, rcond=None)[0] / scale
    residual = y - x @ beta
    return DragFit(
        power=float(beta[0]),
        drag=float(beta[1]),
        induced=float(beta[2]) if lift is not None else 0.0,
        r2=float(1 - residual.var() / y.var()),
    )
