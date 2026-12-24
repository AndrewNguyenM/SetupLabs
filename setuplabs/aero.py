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

import warnings
from dataclasses import dataclass

import numpy as np
from sklearn.exceptions import ConvergenceWarning
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel

from .lap import G, Lap

SMOOTH_S = 0.5  # long enough to remove kerbs and damper movement
AXLES = ("front", "rear")


@dataclass(frozen=True)
class AxleFit:
    mm_per_load: float  # spring deflection per m/s² of vertical load
    mm_per_load_error: float
    load_per_accel: float  # load moved onto this axle by braking and acceleration
    offsets: dict[str, float]  # load at zero deflection, one per run
    spring_rate: float | None  # N/mm that mm_per_load belongs to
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
        "wind": _headwind(lap),
    }
    if lap.has_suspension:
        for axle in AXLES:
            out[f"defl_{axle}"] = lap.axle(axle, "shockDefl", SMOOTH_S)
            out[f"rh_{axle}"] = lap.axle(axle, "rideHeight", SMOOTH_S)
    return out


def _headwind(lap: Lap) -> np.ndarray:
    if not {"WindVel", "WindDir", "YawNorth"} <= set(lap.data):
        return np.zeros(len(lap.data))
    angle = lap.channel("WindDir") - lap.channel("YawNorth")
    return lap.channel("WindVel") * np.cos(angle)


def _steady(s: dict, max_lat: float = 4.0) -> np.ndarray:
    return s["ok"] & (np.abs(s["ay"]) < max_lat) & (s["v"] > 15)


def _run_key(lap: Lap) -> str:
    return lap.run_id or lap.lap_id


def fit_axle(laps: list[Lap], axle: str) -> AxleFit:
    """Calibrates one axle's springs from laps that may come from many runs and setups.

    Vertical load is written as spring force plus braking minus downforce, and solved for all
    laps at once. The spring is shared, scaled by the spring rate each setup used. Each run
    gets its own offset, because perches, tyre temperatures and friction shift it.
    Downforce is allowed to change with ride height here too: a bump lowers the car, which
    adds downforce, and ignoring that makes the springs look softer than they are.
    """
    runs = sorted({_run_key(lap) for lap in laps})
    stiffness = _stiffness(laps, axle)
    parts = []
    for lap in laps:
        s = _signals(lap)
        k = _steady(s)
        v2 = lap.air * s["v"][k] ** 2
        run = np.zeros((k.sum(), len(runs)))
        run[:, runs.index(_run_key(lap))] = 1
        part = {
            "load": lap.mass * s["az"][k],
            "spring": s[f"defl_{axle}"][k] * _relative(lap, axle, stiffness),
            "ax": s["ax"][k],
            "run": run,
            "v2": v2,
            "front": s["rh_front"][k],
            "rear": s["rh_rear"][k],
            "wing": np.full(k.sum(), lap.wing or 0.0),
            "wind": lap.air * s["v"][k] * s["wind"][k],
        }
        parts.append(part)
    d = {name: np.concatenate([p[name] for p in parts]) for name in parts[0]}
    v2, front, rear = d["v2"], d["front"] - d["front"].mean(), d["rear"] - d["rear"].mean()
    shape = [np.ones(len(v2)), front, rear]
    if len(runs) >= 4:  # only a sweep has enough variety for a curved map
        shape += [front**2, rear**2, front * rear]
    if np.ptp(d["wing"]) > 0:
        shape.append(d["wing"] - d["wing"].mean())
    air = [v2 * c for c in shape]
    if len(runs) >= 4 and np.ptp(d["wind"]) > 0:
        air.append(d["wind"])
    x = np.column_stack([d["spring"], d["ax"], d["run"], *air])
    scale = np.abs(x).max(axis=0)
    beta = np.linalg.lstsq(x / scale, d["load"], rcond=None)[0] / scale
    residual = d["load"] - x @ beta
    first = 2 + len(runs)
    lift = -np.column_stack(shape) @ beta[first : first + len(shape)]
    # Neighbouring samples are nearly the same reading, so count one per smoothing window.
    independent = max(len(v2) / (SMOOTH_S * laps[0].rate) - x.shape[1], 1)
    inverse = np.linalg.pinv((x / scale).T @ (x / scale) / len(v2))
    error = np.sqrt(residual.var() * inverse[0, 0] / independent) / scale[0] / abs(beta[0])
    error = np.hypot(error, 0.02)  # what the synthetic car shows remains when noise is averaged out
    deepest = d["spring"] >= np.quantile(d["spring"], 0.97)
    fast = v2 > 40**2
    return AxleFit(
        mm_per_load=float(1 / beta[0]),
        mm_per_load_error=float(error / abs(beta[0])),
        load_per_accel=float(beta[1]),
        offsets={r: float(beta[2 + i]) for i, r in enumerate(runs)},
        spring_rate=stiffness,
        residual_mm=float(residual.std() / abs(beta[0])),
        nonlinearity=float(residual[deepest].mean() / beta[0]),
        downforce_g=float(np.median(lift[fast]) * (250 / 3.6) ** 2 / G)
        if fast.any()
        else float("nan"),
    )


def _stiffness(laps: list[Lap], axle: str) -> float | None:
    """The spring rate the calibration is quoted at. None if any lap's is unknown."""
    rates = [lap.springs.get(axle) for lap in laps]
    return None if None in rates else float(np.median(rates))


def _relative(lap: Lap, axle: str, stiffness: float | None) -> float:
    return lap.springs[axle] / stiffness if stiffness and axle in lap.springs else 1.0


def downforce(lap: Lap, axle: str, fit: AxleFit) -> np.ndarray:
    """Downforce on one axle for every sample, in m/s² (N per kg that axle carries at rest,
    with the reference fuel load)."""
    s = _signals(lap)
    spring = s[f"defl_{axle}"] * _relative(lap, axle, fit.spring_rate) / fit.mm_per_load
    offset = fit.offsets[_run_key(lap)]
    return spring + fit.load_per_accel * s["ax"] + offset - lap.mass * s["az"]


def collect(laps: list[Lap], fits: dict[str, AxleFit], min_speed: float = 40.0) -> dict:
    """Ride heights and lift coefficients (downforce / v²) from the steady, fast samples.

    Braking is left out: it does cover more ride heights, but there the answer rests on the
    small correction for pitch rather than on the springs.
    """
    rows = []
    for lap in laps:
        s = _signals(lap)
        keep = _steady(s) & (s["v"] > min_speed) & (s["brake"] < 0.01)
        lift = [downforce(lap, a, fits[a])[keep] / lap.air / s["v"][keep] ** 2 for a in AXLES]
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
            with warnings.catch_warnings():
                # A length scale at its bound only means the map is flat, or barely sampled.
                warnings.simplefilter("ignore", ConvergenceWarning)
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
        load = downforce(lap, axle, fits[axle]) + lap.mass * s["az"] - G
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
        cols = [1 / v, -lap.air * v**2]
        if lift is not None:
            cols.append(-lap.air * v**2 * lift[i][keep])
        x.append(np.column_stack(cols))
        y.append(lap.mass * s["ax"][keep])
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
