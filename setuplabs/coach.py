"""Coaches the driver: what goes wrong in each corner, how good the braking is, what to try.

Everything is judged against the driver's own laps, in two ways. Advice marked as proven comes
from comparing laps: the habit has to go with lost time here more often than chance allows.
The braking grades also compare each stop with the grip this car has shown, so a habit that is
the same on every lap can still be noticed. No faster driver is involved, so a corner that is
always driven equally badly can look fine.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import false_discovery_control, spearmanr

from .aero import fit_drag
from .corners import Corner, LapLoss, time_at
from .grip import SMOOTH_S, TURNING
from .lap import G, Lap, lap_position

BRAKING = 0.1  # pedal
SAME_STOP_S = 0.3  # a shorter gap than this is one stop with a stutter, not two
MIN_STOP_KMH = 10  # a stop that slows the car less is a dab, with nothing to judge
HARD_STOP_KMH = 70  # below this a light brake can be the right one
TURN_IN_KMH = 45  # below this it is a touch of the brakes in a bend, not braking into a turn
MIN_SAMPLES = 20
MIN_PASSES = 8  # clean passes needed before comparing them can prove anything
FALSE_ALARMS = 0.05  # share of the proven habits that may be chance
WORTH_S = 0.05  # typical loss below which a corner needs no advice

# What a driver can check on track.
AIMS = ("arrive", "brake_at", "peak", "slowest", "power")

GOOD, CLOSE, WORK = "good", "close", "work"


@dataclass(frozen=True)
class Pass:
    """One lap through one corner. Values are None where there was nothing to measure."""

    arrive: float  # highest speed before braking, km/h
    slowest: float  # km/h
    slow_at: float  # metres round the lap
    coast: float  # seconds with neither pedal pressed
    power: float | None = None  # metres from the slowest point to full throttle
    brake_at: float | None = None  # metres round the lap
    turn_at: float | None = None  # metres round the lap where the car starts to turn
    peak: float | None = None  # pedal, 0 to 1
    build: float | None = None  # seconds from touching the pedal to pressing it properly
    drop: float | None = None  # km/h lost in the stop
    straight: float | None = None  # share of the grip used while braking in a straight line
    straight_m: float = 0.0
    trail: float | None = None  # share of the grip used while braking and turning

    @property
    def points(self) -> dict[str, float]:
        """Where the driver does what, in metres round the lap, in driving order."""
        full = None if self.power is None else self.slow_at + self.power
        found = {"brake": self.brake_at, "turn": self.turn_at, "slow": self.slow_at, "full": full}
        return {name: at for name, at in found.items() if at is not None}


@dataclass(frozen=True)
class Habit:
    """A difference between passes that may cost time. `sign` is +1 if more of it is slower."""

    measure: str
    sign: int
    size: float  # the smallest difference worth mentioning
    key: str


HABITS = (
    Habit("arrive", -1, 2, "arrive"),
    Habit("brake_at", -1, 3, "early"),
    Habit("brake_at", 1, 3, "late"),
    Habit("build", 1, 0.08, "build"),
    Habit("straight", -1, 0.04, "pressure"),
    Habit("trail", -1, 0.04, "trail"),
    Habit("slowest", -1, 2, "overslow"),
    Habit("slowest", 1, 2, "rush"),
    Habit("coast", 1, 0.15, "coast"),
    Habit("power", 1, 5, "power"),
)


@dataclass(frozen=True)
class Advice:
    key: str  # what to work on: a Habit's key, or "steady" for an uneven braking point
    proven: bool  # the driver's own laps show it. Otherwise it is general driving advice
    quick: float | None = None  # typical value on the quicker passes
    rest: float | None = None  # and on the others


@dataclass(frozen=True)
class Braking:
    """How one braking zone is driven. A grade is None where it can't be judged."""

    grades: dict[str, str | None]  # pressure, build, trail and steady
    pressure: float | None  # share of the driver's own best stops
    build: float
    trail: float | None
    spread: float  # metres: the middle half of the braking points
    room: float | None  # metres later the car could brake with the pressure of the best stops

    @property
    def grade(self) -> str:
        """The worst part decides."""
        found = set(self.grades.values())
        return next((g for g in (WORK, CLOSE) if g in found), GOOD)


@dataclass(frozen=True)
class CornerCoaching:
    passes: list[Pass]  # one for each lap
    quick: list[int]  # laps of the quicker third of the clean passes
    rest: list[int]  # the other clean laps
    phases: dict[str, float]  # seconds the other clean passes lose on average, by part
    braking: Braking | None
    advice: list[Advice]
    usual_lap: int | None  # the lap that lost closest to the typical amount here

    def aim(self, measure: str) -> list[float] | None:
        """The typical value on the quicker passes, then on the others."""
        values = [
            _median([self.passes[i] for i in laps], measure) for laps in (self.quick, self.rest)
        ]
        return None if None in values else values


@dataclass(frozen=True)
class Coaching:
    corners: list[CornerCoaching]
    limit_seen: bool  # whether these laps show how hard this car can brake
    comparable: bool  # whether there were enough passes to prove a habit


@dataclass(frozen=True)
class Limits:
    """The most grip the tires gave at each speed, in m/s²."""

    speeds: np.ndarray
    brake: np.ndarray
    corner: np.ndarray
    seen: bool

    def used(self, s: dict[str, np.ndarray]) -> np.ndarray:
        """Share of the grip used at each sample. Braking and turning share one tire."""
        brake = np.maximum(s["brake_force"], 0) / np.interp(s["v"], self.speeds, self.brake)
        return np.hypot(brake, s["lat"] / np.interp(s["v"], self.speeds, self.corner))


def coach(laps: list[Lap], losses: LapLoss) -> Coaching | None:
    """None if the laps have too little hard driving to measure the car's grip."""
    try:
        drag = max(fit_drag(laps).drag, 0)
    except ValueError:
        return None
    signals = [_signals(lap, drag) for lap in laps]
    limits = _limits(signals)
    if limits is None:
        return None
    length = float(laps[0].distance()[-1])
    passes = [
        [
            _pass(lap, s, (corner.start, corner.end), limits, length)
            for lap, s in zip(laps, signals, strict=True)
        ]
        for corner in losses.corners
    ]
    proven = _proven(losses.corners, passes)
    hard = [
        p.straight
        for corner, found in zip(losses.corners, passes, strict=True)
        for p, wide in zip(found, corner.wide, strict=True)
        if p.straight is not None and p.drop >= HARD_STOP_KMH and not wide
    ]
    target = float(np.quantile(hard, 0.9)) if hard and limits.seen else None
    out = []
    for corner, found, habits in zip(losses.corners, passes, proven, strict=True):
        clean = [i for i, wide in enumerate(corner.wide) if not wide]
        braking = _braking([found[i] for i in clean], target)
        quick, rest = _split(corner)
        out.append(
            CornerCoaching(
                passes=found,
                quick=quick,
                rest=rest,
                phases=_phases(laps, corner, found, quick, rest, length),
                braking=braking,
                advice=_advice(corner, braking, habits),
                usual_lap=min(
                    rest, key=lambda i: abs(corner.losses[i] - corner.typical), default=None
                ),
            )
        )
    enough = any(len(c.wide) - sum(c.wide) >= MIN_PASSES for c in losses.corners)
    return Coaching(out, limits.seen, enough)


def _signals(lap: Lap, drag: float) -> dict[str, np.ndarray]:
    v = lap.channel("Speed", SMOOTH_S)
    abs_on = lap.data["ABSActive"].to_numpy(bool) if "ABSActive" in lap.data else np.zeros(len(v))
    return {
        "v": v,
        "lat": np.abs(lap.channel("LatAccel", SMOOTH_S)),
        "brake_force": -lap.channel("LongAccel", SMOOTH_S) - drag * v**2,
        "pedal": lap.channel("Brake"),
        "throttle": lap.channel("Throttle"),
        "abs": abs_on.astype(bool),
        # Crests and dips change the grip, so leave them out of what the car can do.
        "level": lap.on_track() & (np.abs(lap.channel("VertAccel", SMOOTH_S) - G) < 2.5),
    }


def _limits(signals: list[dict[str, np.ndarray]]) -> Limits | None:
    s = {key: np.concatenate([part[key] for part in signals]) for key in signals[0]}
    straight = s["level"] & (s["lat"] < TURNING) & (s["pedal"] > 0.3)
    turning = s["level"] & (s["lat"] > 6)
    speeds = np.arange(10, 90, 5.0)

    def most(values, keep):
        found = []
        for low in speeds:
            here = keep & (s["v"] >= low) & (s["v"] < low + 5)
            enough = here.sum() >= MIN_SAMPLES
            found.append(np.quantile(values[here], 0.95) if enough else np.nan)
        known = ~np.isnan(found)
        if not known.any():
            return None
        # Downforce only adds grip, so a faster band can't have less than a slower one. If it
        # seems to, the car was simply not at its limit there.
        filled = np.interp(speeds, speeds[known], np.array(found)[known])
        return np.maximum.accumulate(filled)

    brake, corner = most(s["brake_force"], straight), most(s["lat"], turning)
    if brake is None or corner is None:
        return None
    # The ABS working in a straight line shows the limit. So does braking about as hard as
    # the car corners. With neither, the driver may never have found it.
    on_abs = (straight & s["abs"]).sum() >= MIN_SAMPLES
    fast = speeds >= 30
    seen = bool(on_abs or np.median(brake[fast] / corner[fast]) >= 0.85)
    return Limits(speeds + 2.5, brake, corner, seen)


def passes_of(lap: Lap, sections: list[tuple[float, float]], length: float) -> list[Pass]:
    """Another driver's lap, cut the same way. One lap can't show the grip, so that is left out."""
    s = _signals(lap, drag=0)
    return [_pass(lap, s, section, None, length) for section in sections]


def _pass(
    lap: Lap, s: dict, section: tuple[float, float], limits: Limits | None, length: float
) -> Pass:
    where = lap_position(lap)
    a, b = np.searchsorted(where, section)
    low = a + int(np.argmin(s["v"][a:b]))
    kmh, metres = s["v"] * 3.6, where * length
    pedal, throttle = s["pedal"], s["throttle"]
    flat = _held(throttle[low:b] > 0.95, round(SAME_STOP_S * lap.rate))
    out = {
        "slowest": float(kmh[low]),
        "slow_at": float(metres[low]),
        "coast": float(((pedal[a:b] < 0.05) & (throttle[a:b] < 0.1)).sum() / lap.rate),
        "power": None if flat is None else float(metres[low + flat] - metres[low]),
    }
    stop = _main_stop(s, a, low, round(SAME_STOP_S * lap.rate))
    if stop is None or kmh[stop[0]] - kmh[stop[1] - 1] < MIN_STOP_KMH:
        return Pass(arrive=float(kmh[a : low + 1].max()), **out)
    start, end = stop
    part = {key: values[start:end] for key, values in s.items()}
    turned = np.flatnonzero(part["lat"] >= TURNING)
    turn = int(turned[0]) if len(turned) else end - start
    early = part["pedal"][: round(lap.rate)]
    out |= {
        "brake_at": float(metres[start]),
        "turn_at": float(metres[min(start + turn, end - 1)]),
        "peak": float(part["pedal"].max()),
        "build": float(np.argmax(early >= 0.9 * early.max()) / lap.rate),
        "drop": float(kmh[start] - kmh[end - 1]),
    }
    if limits is None:
        return Pass(arrive=float(kmh[a : start + 1].max()), **out)
    used = limits.used(part)
    if turn >= MIN_SAMPLES:
        out["straight"] = float(used[:turn].mean())
        out["straight_m"] = float(metres[start + turn - 1] - metres[start])
    if end - start - turn >= MIN_SAMPLES:
        out["trail"] = float(used[turn:].mean())
    return Pass(arrive=float(kmh[a : start + 1].max()), **out)


def _main_stop(s: dict, a: int, low: int, gap: int) -> tuple[int, int] | None:
    """The braking that slows the car most on the way to the slowest point."""
    on = np.concatenate([[False], s["pedal"][a : low + 1] > BRAKING, [False]])
    stops: list[list[int]] = []
    for start, end in np.flatnonzero(np.diff(on.astype(int))).reshape(-1, 2) + a:
        if stops and start - stops[-1][1] < gap:
            stops[-1][1] = int(end)
        else:
            stops.append([int(start), int(end)])
    if not stops:
        return None
    start, end = max(stops, key=lambda stop: s["v"][stop[0]] - s["v"][stop[1] - 1])
    return start, end


def _held(on: np.ndarray, samples: int) -> int | None:
    """Where `on` first stays true for that many samples."""
    if len(on) < samples:
        return None
    runs = np.convolve(on, np.ones(samples), "valid") >= samples
    return int(np.argmax(runs)) if runs.any() else None


def _split(corner: Corner) -> tuple[list[int], list[int]]:
    """The clean passes, as the quicker third and the others."""
    clean = [i for i in np.argsort(corner.losses, kind="stable") if not corner.wide[i]]
    third = max(1, round(len(clean) / 3))
    return [int(i) for i in clean[:third]], [int(i) for i in clean[third:]]


def _phases(laps, corner, passes, quick, rest, length) -> dict[str, float]:
    """Splits the time between the quicker passes and the others into parts of the corner."""
    turns = [p.turn_at for p in passes if p.turn_at is not None]
    edges = {"exit": corner.slowest}
    if len(turns) > len(passes) / 2:
        turn = float(np.median(turns)) / length
        if corner.start < turn < corner.slowest:
            edges = {"middle": turn, **edges}
    cuts = np.array([corner.start, *edges.values(), corner.end])
    if not quick or not rest:
        return {}
    times = np.array([np.diff(time_at(lap, cuts)) for lap in laps])
    lost = times[rest].mean(axis=0) - times[quick].mean(axis=0)
    return dict(zip(["entry", *edges], lost.tolist(), strict=True))


def _median(passes: list[Pass], measure: str) -> float | None:
    values = [v for p in passes if (v := getattr(p, measure)) is not None]
    return float(np.median(values)) if len(values) > len(passes) / 2 else None


def _braking(passes: list[Pass], target: float | None) -> Braking | None:
    stops = [p for p in passes if p.brake_at is not None]
    if len(stops) < 3 or len(stops) <= len(passes) / 2:
        return None
    build, trail = _median(stops, "build"), _median(stops, "trail")
    spread = float(np.subtract(*np.quantile([p.brake_at for p in stops], [0.75, 0.25])))
    straight, pressure, room = _median(stops, "straight"), None, None
    drop = _median(stops, "drop")
    if drop < TURN_IN_KMH:
        trail = None
    if target and straight is not None and drop >= HARD_STOP_KMH:
        pressure = straight / target
        # The same speed comes off in less distance if the tires do more of the work.
        saved = [p.straight_m * (1 - p.straight / target) for p in stops if p.straight is not None]
        room = max(float(np.median(saved)), 0.0)
    return Braking(
        grades={
            "pressure": _grade(pressure, 0.95, 0.88),
            "build": _grade(-build, -0.35, -0.5),
            "trail": _grade(trail, 0.9, 0.8),
            "steady": _grade(-spread, -6, -12),
        },
        pressure=pressure,
        build=build,
        trail=trail,
        spread=spread,
        room=room,
    )


def _grade(value: float | None, good: float, close: float) -> str | None:
    if value is None:
        return None
    value = round(value, 2)  # as the app shows it
    return GOOD if value >= good else CLOSE if value >= close else WORK


def _proven(corners: list[Corner], passes: list[list[Pass]]) -> list[list[Advice]]:
    """Habits that go with lost time, allowing for how many were looked at."""
    tests, chances = [], []
    for index, (corner, found) in enumerate(zip(corners, passes, strict=True)):
        quick, rest = _split(corner)
        for measure in dict.fromkeys(habit.measure for habit in HABITS):
            pairs = [
                (value, corner.losses[i])
                for i in quick + rest
                if (value := getattr(found[i], measure)) is not None
            ]
            if len(pairs) < MIN_PASSES or np.ptp(pairs, axis=0).min() == 0:
                continue
            rho, chance = spearmanr(*zip(*pairs, strict=True))
            tests.append((index, measure, float(rho)))
            chances.append(chance)
    out: list[list[Advice]] = [[] for _ in corners]
    if not tests:
        return out
    keep = false_discovery_control(chances) <= FALSE_ALARMS
    ordered = sorted((t for t, ok in zip(tests, keep, strict=True) if ok), key=lambda t: -abs(t[2]))
    for index, measure, rho in ordered:
        habit = next((h for h in HABITS if h.measure == measure and h.sign * rho > 0), None)
        quick, rest = _split(corners[index])
        usual = [_median([passes[index][i] for i in group], measure) for group in (quick, rest)]
        if habit is None or None in usual:
            continue
        if habit.sign * (usual[1] - usual[0]) >= habit.size:
            out[index].append(Advice(habit.key, True, *usual))
    return out


def _advice(corner: Corner, braking: Braking | None, proven: list[Advice]) -> list[Advice]:
    if corner.typical < WORTH_S:
        return []
    out = list(proven)
    if braking:
        weak = [part for part, grade in braking.grades.items() if grade == WORK]
        out += [Advice(part, False) for part in weak if part not in {a.key for a in proven}]
    return out
