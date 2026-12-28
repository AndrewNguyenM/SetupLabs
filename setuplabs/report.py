"""Puts the whole method together for one car: what its files can and cannot support."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from . import aero, grip, noise, optimize
from .lap import Lap, usable
from .lapsim import AeroTable, Car, calibrate, lap_error
from .setups import Setup, alike
from .track import Track, from_laps


def fit_car(
    sweep: list[Lap],
    fits: dict,
    aero_map: aero.AeroMap,
    fast: list[Lap],
    front_share: float = 0.43,
    track: Track | None = None,
):
    """Builds and calibrates the simulator car. `fast` holds laps at full pace on the baseline,
    whose run must also be part of the sweep so that its resting ride height is known. The track
    is measured from those laps unless one is given."""
    first = fast[0]
    front_sink, front = aero.fit_ride_height(sweep, fits, "front")
    rear_sink, rear = aero.fit_ride_height(sweep, fits, "rear")
    table = AeroTable.from_map(aero_map)
    lifts = []
    for lap in sweep:
        f, r = table.lift(*(lap.axle(a, "rideHeight", aero.SMOOTH_S) for a in aero.AXLES))
        lifts.append(front_share * f + (1 - front_share) * r)
    # Without a real sweep, drag from downforce cannot be told apart from plain drag.
    swept = aero_map.spread >= optimize.MIN_SPREAD_MM
    drag = aero.fit_drag(sweep, lifts if swept else None)
    brakes = grip.brake_report(fast)
    # An ABS that works shows the pedal can reach the tyres' limit, wherever it was pressed.
    pedal = 1.0 if brakes.pedal_at_abs is not None else brakes.peak_pedal
    car = Car(
        front_share=front_share,
        front_height=front[first.run_id],
        rear_height=rear[first.run_id],
        front_sink=front_sink,
        rear_sink=rear_sink,
        power=drag.power,
        drag=drag.drag,
        induced=drag.induced,
        brake_force=brakes.decel_per_pedal or 24,
        pedal=pedal,
        air=first.air,
        mass=first.mass,
    )
    track = track or from_laps(fast)
    return calibrate(car, table, track, fast), track, table


def _fastest(laps: list[Lap]) -> Lap:
    return min(laps, key=lambda lap: lap.lap_time)


@dataclass(frozen=True)
class Session:
    run_id: str
    track: str
    error: float  # the simulator's lap time minus the real one, in seconds


@dataclass
class Study:
    """What one car's laps say about one track. Later parts are empty if `problem` is set."""

    car: str
    track: str
    runs: dict[str, list[Lap]]  # usable laps at this track, all on the same setup
    best: Lap
    other_setup_laps: int  # usable laps at this track that were left out
    noise: noise.Noise | None = None
    brakes: grip.BrakeReport | None = None
    fits: dict[str, aero.AxleFit] = field(default_factory=dict)
    spread_mm: float | None = None
    sessions: list[Session] = field(default_factory=list)
    ideas: dict[str, optimize.Advice] = field(default_factory=dict)
    problem: str | None = None  # why no setup change could be judged

    @property
    def laps(self) -> list[Lap]:
        return [lap for laps in self.runs.values() for lap in laps]


# Each idea, the largest changes it may make, and the garage setting it needs.
IDEAS = {
    "Ride height": (optimize.Limits(front_height=(-5, 5), rear_height=(-5, 5)), "RideHeight"),
    "Springs": (
        optimize.Limits(front_spring=(-0.15, 0.15), rear_spring=(-0.15, 0.15)),
        "SpringRate",
    ),
    "Master cylinders": (optimize.Limits(brake_force=(-0.1, 0.25)), "FrontMasterCyl"),
}


def study(
    laps: list[Lap],
    track: str,
    setups: Iterable[Setup] = (),
    progress: Callable[[str], None] = lambda step: None,
    exact: bool = False,
) -> Study:
    """Pools every lap of one car, then judges one track. Springs and downforce belong to the
    car, so laps from other tracks count. Noise and braking belong to the track.

    `track` may be part of the name unless `exact`. With `setups`, ideas about settings the
    car does not have are skipped.
    """
    cars = {lap.car for lap in laps}
    if len(cars) > 1:
        raise ValueError(f"analyse one car at a time, not {', '.join(sorted(cars))}")
    runs: dict[str, list[Lap]] = {}
    for lap in laps:
        runs.setdefault(lap.run_id, []).append(lap)
    runs = {run: good for run, found in runs.items() if (good := usable(found))}

    def is_here(run: str, found: list[Lap]) -> bool:
        if exact:
            return found[0].track == track
        return track.lower() in f"{found[0].track} {run}".lower()

    here = {run: found for run, found in runs.items() if is_here(run, found)}
    if not here:
        raise ValueError(f"no usable laps at {track}")
    # Fuel alone doesn't make a new setup.
    same = alike(setups)

    def setup_of(lap: Lap) -> str:
        return same.get(lap.setup_id, lap.setup_id)

    count = Counter(setup_of(lap) for found in here.values() for lap in found)
    setup_id = count.most_common(1)[0][0]
    here = {run: found for run, found in here.items() if setup_of(found[0]) == setup_id}
    local = [lap for found in here.values() for lap in found]
    out = Study(local[0].car, track, here, _fastest(local), count.total() - len(local))

    progress("Checking your braking")
    try:
        out.brakes = grip.brake_report(local)
    except ValueError:
        pass  # too little full-throttle running to take drag out of the braking
    setup = next((s for s in setups if s.setup_id == setup_id), None)
    try:
        out.noise = noise.measure([[lap.lap_time for lap in found] for found in here.values()])
        _judge_setup(out, runs, setup, setup_of, progress)
    except ValueError as error:
        out.problem = str(error)
    return out


def _judge_setup(
    out: Study,
    runs: dict[str, list[Lap]],
    setup: Setup | None,
    setup_of: Callable[[Lap], str],
    progress: Callable[[str], None],
) -> None:
    progress("Measuring downforce")
    fast = out.best
    pooled = [lap for found in runs.values() for lap in found if lap.has_suspension]
    if not fast.has_suspension:
        raise ValueError("these laps have no ride height or shock data")
    out.fits = {a: aero.fit_axle(pooled, a) for a in aero.AXLES}
    # Wing angle changes the map itself, so only laps with this setup's wing can draw it.
    same_wing = [lap for lap in pooled if lap.wing == fast.wing]
    aero_map = aero.AeroMap(aero.collect(same_wing, out.fits))
    out.spread_mm = aero_map.spread

    progress("Checking the simulator against your other sessions")
    baseline = [lap for lap in same_wing if setup_of(lap) == setup_of(fast)]
    tracks: dict[str, list[Lap]] = {}
    for found in runs.values():
        tracks.setdefault(found[0].track, []).extend(found)
    maps = {name: from_laps(found) for name, found in tracks.items()}
    where = maps[fast.track]
    share = fast.front_share or 0.48
    car, _, table = fit_car(baseline, out.fits, aero_map, [fast], share, where)
    for run, found in runs.items():
        if run == fast.run_id or found[0].wing != fast.wing:
            continue
        lap = _fastest(found)
        unseen = replace(car, air=lap.air, mass=lap.mass)
        error, _ = lap_error(unseen, table, maps[lap.track], lap)
        out.sessions.append(Session(run, lap.track, error))

    errors = [session.error for session in out.sessions]
    evidence = optimize.Evidence(max(out.noise.sd, optimize.MIN_GAIN), errors, out.fits)
    for name, (limits, setting) in IDEAS.items():
        if setup and not any(s.name == setting for s in setup.settings):
            continue
        progress(f"Trying changes: {name.lower()}")
        out.ideas[name] = optimize.recommend(car, aero_map, where, limits, evidence, maps=12)


def analyse(laps: list[Lap], track: str, setups: Iterable[Setup] = ()) -> str:
    """The study as text."""
    found = study(laps, track, setups)
    out = [
        f"{found.car}, {track}: {len(found.laps)} usable laps in {len(found.runs)} runs on one setup"
    ]
    if found.noise:
        visible = found.noise.smallest_visible_gain(8)
        out.append(
            f"Lap-to-lap noise {found.noise.sd:.2f} s. "
            f"Eight laps on each setup show a gain of {visible:.2f} s."
        )
    if found.brakes:
        out.append(f"Brakes: {found.brakes.finding}")
    if found.fits:
        out.append(
            "Downforce at 250 km/h, as a share of axle weight: "
            + ", ".join(f"{a} {fit.downforce_g:.0%}" for a, fit in found.fits.items())
        )
    if found.spread_mm is not None:
        out.append(
            f"Ride heights moved independently by {found.spread_mm:.1f} mm at this wing angle."
        )
    out += [f"  Simulator on {s.run_id}: {s.error:+.2f} s" for s in found.sessions]
    for name, advice in found.ideas.items():
        verdict = "worth a test drive" if advice.test_it else "keep the setup"
        out.append(f"{name}: {verdict}. Predicted gain {advice.gain:.2f} s")
        out += [f"  - {reason}" for reason in advice.reasons]
    if found.problem:
        out.append(f"The setup could not be judged: {found.problem}")
    return "\n".join(out)
