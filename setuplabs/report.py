"""Puts the whole method together for one car: what its files can and cannot support."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from . import aero, grip, noise, optimize
from .lap import Lap, usable
from .lapsim import AeroTable, Car, calibrate, lap_error
from .track import from_lap


def fit_car(
    sweep: list[Lap],
    fits: dict,
    aero_map: aero.AeroMap,
    fast: list[Lap],
    front_share: float = 0.43,
):
    """Builds and calibrates the simulator car. `fast` holds laps at full pace on the baseline,
    whose run must also be part of the sweep so that its resting ride height is known."""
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
    track = from_lap(first)
    return calibrate(car, table, track, fast), track, table


def _fastest(laps: list[Lap]) -> Lap:
    return min(laps, key=lambda lap: lap.lap_time)


def analyse(laps: list[Lap], track: str) -> str:
    """Pools every lap of one car, then judges one track. Springs and downforce belong to the
    car, so laps from other tracks count. Noise and braking belong to the track."""
    cars = {lap.car for lap in laps}
    if len(cars) > 1:
        raise ValueError(f"analyse one car at a time, not {', '.join(sorted(cars))}")
    runs: dict[str, list[Lap]] = {}
    for lap in laps:
        runs.setdefault(lap.run_id, []).append(lap)
    runs = {run: good for run, found in runs.items() if (good := usable(found))}
    here = {r: ls for r, ls in runs.items() if track.lower() in f"{ls[0].track} {r}".lower()}
    if not here:
        raise ValueError(f"no usable laps at {track}")
    setup = Counter(lap.setup_id for ls in here.values() for lap in ls).most_common(1)[0][0]
    here = {r: ls for r, ls in here.items() if ls[0].setup_id == setup}
    local = [lap for ls in here.values() for lap in ls]
    out = [f"{local[0].car}, {track}: {len(local)} usable laps in {len(here)} runs on one setup"]

    spread = noise.measure([[lap.lap_time for lap in ls] for ls in here.values()])
    visible = spread.smallest_visible_gain(8)
    out.append(
        f"Lap-to-lap noise {spread.sd:.2f} s. Eight laps on each setup show a gain of {visible:.2f} s."
    )
    out.append(f"Brakes: {grip.brake_report(local).finding}")

    pooled = [lap for ls in runs.values() for lap in ls if lap.has_suspension]
    fits = {a: aero.fit_axle(pooled, a) for a in aero.AXLES}
    out.append(
        "Downforce at 250 km/h, as a share of axle weight: "
        + ", ".join(f"{a} {fit.downforce_g:.0%}" for a, fit in fits.items())
    )
    # Wing angle changes the map itself, so only laps with this setup's wing can draw it.
    same_wing = [lap for lap in pooled if lap.wing == local[0].wing]
    aero_map = aero.AeroMap(aero.collect(same_wing, fits))
    out.append(f"Ride heights moved independently by {aero_map.spread:.1f} mm at this wing angle.")

    order = sorted(here, key=lambda r: _fastest(here[r]).lap_time)
    baseline = [lap for lap in same_wing if lap.setup_id == setup]
    share = local[0].front_share or 0.48
    fast = _fastest(here[order[0]])
    car, where, table = fit_car(baseline, fits, aero_map, [fast], share)
    errors = []
    for run, ls in runs.items():
        if run == order[0] or ls[0].wing != local[0].wing:
            continue
        lap = _fastest(ls)
        unseen = replace(car, air=lap.air, mass=lap.mass)
        path = where if run in here else from_lap(lap)
        errors.append(lap_error(unseen, table, path, lap)[0])
        out.append(f"  Simulator on {run}: {errors[-1]:+.2f} s")

    evidence = optimize.Evidence(max(spread.sd, optimize.MIN_GAIN), errors, fits)
    searches = {
        "Ride height": optimize.Limits(front_height=(-5, 5), rear_height=(-5, 5)),
        "Springs": optimize.Limits(front_spring=(-0.15, 0.15), rear_spring=(-0.15, 0.15)),
        "Master cylinders": optimize.Limits(brake_force=(-0.1, 0.25)),
    }
    for name, limits in searches.items():
        advice = optimize.recommend(car, aero_map, where, limits, evidence, maps=12)
        verdict = "worth a test drive" if advice.test_it else "keep the setup"
        out.append(f"{name}: {verdict}. Predicted gain {advice.gain:.2f} s")
        out += [f"  - {reason}" for reason in advice.reasons]
    return "\n".join(out)
