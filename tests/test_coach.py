from dataclasses import replace

import numpy as np
import pytest

from setuplabs import coach, synthetic
from setuplabs.coach import CLOSE, GOOD, WORK, Pass
from setuplabs.corners import find_losses


def stop(**changes):
    usual = Pass(
        arrive=250, slowest=90, slow_at=1150, coast=0, brake_at=1000, turn_at=1100, peak=0.9,
        build=0.2, drop=150, straight=0.9, straight_m=100, trail=0.95,
    )  # fmt: skip
    return replace(usual, **changes)


@pytest.fixture(scope="module")
def coached():
    """Twelve laps by a driver who leaves a different margin each time."""
    paces = 1 - 0.004 * np.random.default_rng(3).permutation(12)
    laps = [synthetic.lap(number=i, seed=i, pace=pace) for i, pace in enumerate(paces)]
    losses = find_losses(laps)
    return laps, losses, coach.coach(laps, losses)


def test_a_habit_that_costs_time_is_found(coached):
    _, losses, found = coached
    assert found.comparable and len(found.corners) == len(losses.corners)
    proven = [a for corner in found.corners for a in corner.advice if a.proven]
    slow = [a for a in proven if a.key == "overslow"]
    assert slow and all(a.quick > a.rest for a in slow)
    # This driver is never quicker for slowing down more.
    assert not any(a.key == "rush" for a in proven)


def test_the_parts_of_a_corner_add_up(coached):
    _, losses, found = coached
    for corner, coaching in zip(losses.corners, found.corners, strict=True):
        lost = np.array(corner.losses)
        gap = lost[coaching.rest].mean() - lost[coaching.quick].mean()
        assert sum(coaching.phases.values()) == pytest.approx(gap, abs=0.02)


def test_chance_is_not_called_a_habit(coached):
    _, losses, found = coached
    rng = np.random.default_rng(0)
    alarms = 0
    for _ in range(40):
        mixed = [replace(c, losses=rng.permutation(c.losses).tolist()) for c in losses.corners]
        alarms += any(coach._proven(mixed, [c.passes for c in found.corners]))
    assert alarms <= 6


def test_too_few_laps_prove_nothing(coached):
    laps = coached[0][:5]
    found = coach.coach(laps, find_losses(laps))
    assert not found.comparable
    assert not any(a.proven for corner in found.corners for a in corner.advice)


def test_laps_that_ran_wide_are_left_out(coached):
    laps, losses, _ = coached
    wide = [i == 0 for i in range(len(laps))]
    found = coach.coach(laps, replace(losses, corners=[replace(losses.corners[0], wide=wide)]))
    assert 0 not in found.corners[0].quick + found.corners[0].rest


def test_braking_is_graded():
    good = coach._braking([stop()] * 5, target=0.9)
    assert good.grade == GOOD and set(good.grades.values()) == {GOOD} and good.room == 0
    soft = coach._braking([stop(straight=0.72)] * 5, target=0.9)
    assert soft.grade == soft.grades["pressure"] == WORK
    assert soft.room == pytest.approx(20)  # a fifth of the 100 m
    slow = coach._braking([stop(build=0.45)] * 5, target=0.9)
    assert slow.grade == slow.grades["build"] == CLOSE
    points = [stop(brake_at=at) for at in (980, 990, 1000, 1010, 1020)]
    assert coach._braking(points, target=0.9).grades["steady"] == WORK


def test_braking_is_not_judged_where_it_cannot_be():
    # Light braking can be right, and an unknown limit gives nothing to compare with.
    light = coach._braking([stop(drop=60, straight=0.3)] * 5, target=0.9)
    assert light.grades["pressure"] is None and light.grades["trail"] == GOOD
    touch = coach._braking([stop(drop=30, straight=0.3, trail=0.4)] * 5, target=0.9)
    assert touch.grades["trail"] is None and touch.grade == GOOD
    assert coach._braking([stop()] * 5, target=None).grades["pressure"] is None
    assert coach._braking([stop(), stop(brake_at=None)], target=0.9) is None


def test_the_marked_points_come_in_driving_order(coached):
    _, losses, found = coached
    for corner, coaching in zip(losses.corners, found.corners, strict=True):
        for one in coaching.passes:
            at = list(one.points.values())
            assert at == sorted(at)
            assert one.points["slow"] / 5000 == pytest.approx(corner.slowest, abs=0.01)
    assert "full" not in stop(power=None).points


def test_two_presses_close_together_are_one_stop():
    pedal = np.zeros(200)
    pedal[20:60] = pedal[65:100] = 0.8
    pedal[150:160] = 0.3
    signals = {"pedal": pedal, "v": np.linspace(70, 20, 200)}
    assert coach._main_stop(signals, 0, 199, gap=18) == (20, 100)
