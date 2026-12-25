"""Searches for a faster setup, then tries hard to reject it.

A search over a model always finds something, because it finds the model's mistakes. So the
default answer is to keep the current setup, and a change must pass every check to be
suggested for a test drive.
"""

from __future__ import annotations

from dataclasses import astuple, dataclass, field, fields

import numpy as np
from scipy.optimize import differential_evolution

from .aero import AeroMap, AxleFit
from .lapsim import AeroTable, Car, Change, simulate
from .track import Track

MIN_GAIN = 0.1  # seconds
MIN_SPREAD_MM = 6.0  # independent ride-height movement an aero map needs
MAX_UNSEEN_ERROR = 0.3  # seconds
MAX_UNSUPPORTED = 0.02  # share of the lap spent at ride heights nobody measured
CONFIDENCE = 0.8
MAX_MISFIT_MM = 1.5  # at full squash, before the springs count as non-linear

# What counts as a small step in each setting. Setups within one step are "similar".
_STEP = Change(front_height=2, rear_height=2, front_spring=0.1, rear_spring=0.1, brake_force=0.05)


@dataclass(frozen=True)
class Limits:
    """The largest change in each setting, as (lowest, highest). Zero width leaves it alone."""

    front_height: tuple[float, float] = (0, 0)
    rear_height: tuple[float, float] = (0, 0)
    front_spring: tuple[float, float] = (0, 0)
    rear_spring: tuple[float, float] = (0, 0)
    brake_force: tuple[float, float] = (0, 0)


@dataclass(frozen=True)
class PastTest:
    change: Change
    gain: float  # measured seconds, positive is faster


@dataclass(frozen=True)
class Evidence:
    lap_noise: float  # smallest gain the driver's laps can show, in seconds
    unseen_errors: list[float]  # simulator lap-time error on sessions it was not fitted to
    axle_fits: dict[str, AxleFit]
    tested: list[PastTest] = field(default_factory=list)


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool | None  # None: it does not apply, or an earlier check already failed
    note: str  # what was measured, in a few words
    reasons: tuple[str, ...] = ()  # why it failed, in full


@dataclass(frozen=True)
class Advice:
    change: Change  # what the search liked best, even if it was rejected
    gain: float
    gain_low: float  # the gain is at least this with 80% confidence, given the aero map
    checks: list[Check]

    @property
    def reasons(self) -> list[str]:
        """Why not. Empty means the change is worth a test drive."""
        return [reason for check in self.checks for reason in check.reasons]

    @property
    def test_it(self) -> bool:
        return not self.reasons


def physics_problems(fits: dict[str, AxleFit]) -> list[str]:
    """Basic checks on the spring calibration that everything else is built on."""
    out = []
    for axle, fit in fits.items():
        if fit.mm_per_load <= 0:
            out.append(f"the {axle} springs appear to extend under load, which is impossible")
        elif fit.mm_per_load_error > 0.15 * fit.mm_per_load:
            out.append(f"the {axle} spring calibration is too uncertain")
        # The reference project once had bars 15 times too stiff. An error like that would
        # show up here as downforce no GT car makes.
        elif not 0.15 < fit.downforce_g < 2.5:
            out.append(f"the {axle} downforce at 250 km/h comes out at {fit.downforce_g:.2f} g")
        if abs(fit.nonlinearity) > MAX_MISFIT_MM:
            out.append(f"the {axle} looks like it is on its bump rubbers, which is not modelled")
    return out


def _similar(a: Change, b: Change) -> bool:
    gaps = [abs(x - y) / s for x, y, s in zip(astuple(a), astuple(b), astuple(_STEP), strict=True)]
    return max(gaps) <= 1


def _unsupported(car: Car, table: AeroTable, aero: AeroMap, track: Track) -> float:
    """Share of the fast part of the lap at ride heights far from any measurement."""
    result = simulate(car, table, track)
    fast = result.v > 40
    heights = np.column_stack([result.front_height, result.rear_height])[fast]
    return float(1 - aero.supported(heights).mean()) if len(heights) else 0.0


def recommend(
    car: Car,
    aero: AeroMap,
    track: Track,
    limits: Limits,
    evidence: Evidence,
    maps: int = 20,
    seed: int = 0,
) -> Advice:
    table = AeroTable.from_map(aero)
    base = simulate(car, table, track).lap_time
    names = [f.name for f in fields(Limits) if np.ptp(getattr(limits, f.name)) > 0]
    if not names:
        raise ValueError("every limit is zero, so there is nothing to search")

    def change_for(x) -> Change:
        return Change(**dict(zip(names, map(float, x), strict=True)))

    found = differential_evolution(
        lambda x: simulate(change_for(x).apply(car), table, track).lap_time,
        [getattr(limits, n) for n in names],
        popsize=6,
        maxiter=12,
        tol=1e-4,
        seed=seed,
        polish=False,
    )
    change = _drop_idle_parts(change_for(found.x), car, table, track)
    changed = change.apply(car)
    gain = base - simulate(changed, table, track).lap_time

    # Repeat the comparison on maps that fit the data equally well.
    gains = [
        simulate(car, t, track).lap_time - simulate(changed, t, track).lap_time
        for t in AeroTable.samples(aero, maps, seed)
    ]
    gain_low = float(min(np.quantile(gains, 1 - CONFIDENCE), gain))

    unsupported = 0.0
    if _moves_the_car(change):
        unsupported = _unsupported(changed, table, aero, track)
    checks = _checks(change, gain, gain_low, unsupported, aero.spread, evidence)
    return Advice(change, gain, gain_low, checks)


def _moves_the_car(change: Change) -> bool:
    """Anything but the brakes changes the ride height, and so relies on the aero map."""
    return any(astuple(change)[:4])


def _checks(
    change: Change,
    gain: float,
    gain_low: float,
    unsupported: float,
    spread: float,
    evidence: Evidence,
) -> list[Check]:
    def check(name: str, passed: bool, note: str, reason: str) -> Check:
        return Check(name, bool(passed), note, () if passed else (reason,))

    problems = physics_problems(evidence.axle_fits)
    out = [
        Check(
            "The spring readings make sense",
            not problems,
            f"{len(problems)} problem{'s' * (len(problems) > 1)}" if problems else "",
            tuple(problems),
        )
    ]

    needed = max(MIN_GAIN, evidence.lap_noise)
    enough = gain >= needed
    out.append(
        check(
            f"The gain is bigger than the {needed:.2f} s your laps can show",
            enough,
            f"{gain:.2f} s",
            f"the predicted gain of {gain:.2f} s is below the {needed:.2f} s your laps can show",
        )
    )
    name = "The gain holds on other possible downforce maps"
    if enough:
        reason = (
            f"the gain could be as small as {gain_low:.2f} s, given what is unknown about the aero"
        )
        out.append(check(name, gain_low >= needed, f"at least {gain_low:.2f} s", reason))
    else:
        out.append(Check(name, None, "Not reached"))

    name = f"The simulator is within {MAX_UNSEEN_ERROR:.1f} s on other sessions"
    if evidence.unseen_errors:
        worst = max(map(abs, evidence.unseen_errors))
        reason = f"the simulator was {worst:.2f} s wrong on a session it had not seen"
        out.append(check(name, worst <= MAX_UNSEEN_ERROR, f"{worst:.2f} s off", reason))
    else:
        reason = "the simulator has not been checked on a session it has not seen"
        out.append(check(name, False, "no other session", reason))

    moved = f"Front and rear heights moved {MIN_SPREAD_MM:.0f} mm independently"
    driven = "You have driven at those ride heights"
    if _moves_the_car(change):
        reason = (
            f"front and rear ride heights only moved {spread:.1f} mm independently, "
            f"and the aero map needs {MIN_SPREAD_MM:.0f} mm"
        )
        out.append(check(moved, spread >= MIN_SPREAD_MM, f"{spread:.1f} mm", reason))
        reason = "it runs at ride heights that have not been driven"
        note = "" if unsupported <= MAX_UNSUPPORTED else f"{unsupported:.0%} is new"
        out.append(check(driven, unsupported <= MAX_UNSUPPORTED, note, reason))
    else:
        out += [Check(moved, None, "Not needed"), Check(driven, None, "Not needed")]

    slower = [p for p in evidence.tested if p.gain < 0 and _similar(p.change, change)]
    out.append(
        Check(
            "No similar setup was already slower",
            not slower if evidence.tested else None,
            f"{len(slower)} slower" if slower else "" if evidence.tested else "No tests yet",
            tuple(
                f"a similar setup was already driven and was {-past.gain:.2f} s slower"
                for past in slower
            ),
        )
    )
    return out


def _drop_idle_parts(change: Change, car: Car, table: AeroTable, track: Track) -> Change:
    """Resets settings that make under 0.01 s of difference, so the advice stays short."""
    best = simulate(change.apply(car), table, track).lap_time
    for f in fields(Change):
        trial = Change(**{g.name: getattr(change, g.name) for g in fields(Change) if g != f})
        if simulate(trial.apply(car), table, track).lap_time < best + 0.01:
            change = trial
    return change
