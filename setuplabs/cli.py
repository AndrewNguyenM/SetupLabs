"""Command line: import files, check the brakes, look at the aero, and run a demonstration."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from . import aero, garage61, grip, ibt, noise, optimize, setups, synthetic
from .lap import Lap
from .lapsim import AeroTable, Car, calibrate, lap_error
from .store import Store


def read_laps(paths: list[str]) -> list[Lap]:
    laps = []
    for path in paths:
        if Path(path).suffix.lower() == ".ibt":
            laps += ibt.load(path).laps()
        else:
            laps.append(garage61.load(path))
    if not laps:
        raise ValueError("no complete laps found")
    return laps


def cmd_import(args):
    store = Store(args.db)
    for path in args.files:
        kind = Path(path).suffix.lower()
        if kind in (".htm", ".html"):
            setup = setups.load_html(path)
            print(
                f"setup {store.add_setup(setup)}: {setup.car}, {setup.name}, {len(setup.settings)} values"
            )
        elif kind == ".ibt":
            file = ibt.load(path)
            sid = store.add_setup(file.setup) if file.setup else None
            laps = file.laps()
            fuel = laps[0].extra.get("fuel_l") if laps else None
            run = store.add_run(
                Path(path).stem, sid, file.car, file.track, purpose=args.purpose, start_fuel_l=fuel
            )
            for lap in laps:
                store.add_lap(lap, "telemetry" if sid else "none")
            print(f"run {run}: {len(laps)} complete laps, setup {sid or 'not in the file'}")
        elif kind == ".csv":
            lap = garage61.load(path)
            if args.setup:
                lap.run_id = args.run or lap.lap_id
                store.add_run(lap.run_id, args.setup, lap.car, lap.track, purpose=args.purpose)
            store.add_lap(lap, "manual" if args.setup else "none")
            print(f"lap {lap.lap_id}: {lap.car}, {lap.track}, {lap.lap_time:.3f} s")
        else:
            raise ValueError(f"{path}: only .csv, .ibt and .htm files can be imported")


def cmd_laps(args):
    for row in Store(args.db).laps():
        linked = row["setup_id"] or "no setup"
        print(f"{row['lap_time']:9.3f}  {row['car']}  {row['track']}  [{linked}]")


def cmd_grip(args):
    report = grip.brake_report(read_laps(args.files))
    print("  speed (km/h)   cornering   braking   share")
    for b in report.bands:
        brake = f"{b.brake_grip / 9.81:7.2f} g  {b.used:6.0%}" if b.used else "      -       -"
        print(f"  {b.low_kmh:4.0f} to {b.high_kmh:4.0f}   {b.corner_grip / 9.81:7.2f} g  {brake}")
    print(f"\n{report.finding}")


def cmd_noise(args):
    runs: dict[str, list[float]] = {}
    for lap in read_laps(args.files):
        if lap.clean is not False:
            runs.setdefault(lap.run_id or "one run", []).append(lap.lap_time)
    result = noise.measure(list(runs.values()))
    print(f"Lap-to-lap noise: {result.sd:.3f} s over {result.laps} laps")
    print(f"Smallest gain 8 laps on each setup would show: {result.smallest_visible_gain(8):.2f} s")


def cmd_aero(args):
    laps = [lap for lap in read_laps(args.files) if lap.has_suspension]
    if not laps:
        raise ValueError("these laps have no ride height or shock data")
    fits = {a: aero.fit_axle(laps, a) for a in aero.AXLES}
    for axle, fit in fits.items():
        print(
            f"{axle}: {fit.mm_per_load * 9.81:.1f} mm of shock travel per g "
            f"(± {fit.mm_per_load_error / fit.mm_per_load:.0%}), downforce at 250 km/h is "
            f"{fit.downforce_g:.0%} of the axle's weight"
        )
    spread = aero.independent_spread(aero.collect(laps, fits)["rh"])
    print(f"Front and rear ride heights moved {spread:.1f} mm independently.")
    if spread < optimize.MIN_SPREAD_MM:
        print(
            f"A map needs at least {optimize.MIN_SPREAD_MM:.0f} mm, so these laps cannot build one."
        )
    for problem in optimize.physics_problems(fits):
        print(f"Warning: {problem}")


def cmd_demo(args):
    """Runs the whole method on the made-up car, where the right answer is known."""
    print("Synthetic data only. Nothing below describes a real car.\n")
    laps = synthetic.sweep()
    fits = {a: aero.fit_axle(laps, a) for a in aero.AXLES}
    aero_map = aero.AeroMap(aero.collect(laps, fits))
    truth = synthetic.lift(aero_map.points[:, 0], aero_map.points[:, 1])
    guess = aero_map.predict(aero_map.points)
    for axle, real in zip(aero.AXLES, truth, strict=True):
        print(f"Aero map, {axle}: typical error {np.mean(np.abs(guess[axle][0] / real - 1)):.1%}")

    fast = [synthetic.lap(run_id="base", number=n, seed=100 + n) for n in range(3)]
    car, track, table = fit_car(laps, fits, aero_map, fast)
    unseen = synthetic.lap(run_id="another day", seed=999)
    error, speed = lap_error(car, table, track, unseen)
    # The laps come from this same simulator, so this can only show that calibration works.
    print(
        f"Simulator on an unseen lap: {error:+.3f} s, {speed * 3.6:.1f} km/h typical speed error\n"
    )

    evidence = optimize.Evidence(lap_noise=0.15, unseen_errors=[error], axle_fits=fits)
    searches = {
        "Ride heights": optimize.Limits(front_height=(-4, 4), rear_height=(-4, 4)),
        "Brake force": optimize.Limits(brake_force=(0, 0.25)),
    }
    for name, limits in searches.items():
        advice = optimize.recommend(car, aero_map, track, limits, evidence)
        real = synthetic.lap().lap_time - synthetic.lap(advice.change).lap_time
        print(f"{name}: predicted gain {advice.gain:.2f} s, true gain {real:.2f} s")
        print(
            "  Worth a test drive."
            if advice.test_it
            else "  Keep the setup: " + "; ".join(advice.reasons)
        )


def fit_car(
    sweep: list[Lap], fits: dict, aero_map: aero.AeroMap, fast: list[Lap], front_share=0.43
):
    """Builds and calibrates the simulator car. `fast` holds laps at full pace on the baseline,
    whose run must also be part of the sweep so that its resting ride height is known."""
    from .track import from_lap

    base = fast[0].run_id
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
    car = Car(
        front_share=front_share, front_height=front[base], rear_height=rear[base],
        front_sink=front_sink, rear_sink=rear_sink,
        power=drag.power, drag=drag.drag, induced=drag.induced,
        brake_force=brakes.decel_per_pedal or 24, pedal=brakes.peak_pedal,
    )  # fmt: skip
    track = from_lap(fast[0])
    return calibrate(car, table, track, fast), track, table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="setuplabs", description=__doc__)
    parser.add_argument("--db", default="data/setuplabs.sqlite", help="local data file")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("import", help="add Garage61 .csv, .ibt or garage .htm files")
    add.add_argument("files", nargs="+")
    add.add_argument("--setup", help="setup ID that .csv laps were driven on")
    add.add_argument("--run", help="name for the run that .csv laps belong to")
    add.add_argument("--purpose", choices=["single_lap", "race", "sweep", "setup_test"])
    add.set_defaults(run_command=cmd_import)
    sub.add_parser("laps", help="list imported laps").set_defaults(run_command=cmd_laps)
    for name, command, text in (
        ("grip", cmd_grip, "compare braking with cornering grip"),
        ("noise", cmd_noise, "measure lap-time noise on one setup"),
        ("aero", cmd_aero, "calibrate the springs and measure downforce"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("files", nargs="+")
        p.set_defaults(run_command=command)
    sub.add_parser("demo", help="run the full method on made-up data").set_defaults(
        run_command=cmd_demo
    )
    args = parser.parse_args(argv)
    try:
        args.run_command(args)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
