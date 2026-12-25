"""Before the model may suggest a change, it has to prove it can say no."""

from dataclasses import replace

import pytest

from setuplabs import optimize
from setuplabs.lapsim import Change
from setuplabs.optimize import Evidence, Limits, PastTest, recommend

BRAKES = Limits(brake_force=(0, 0.3))


@pytest.fixture(scope="module")
def weak(fitted):
    """The fitted car, but with brakes that cannot use the grip. The right answer is more force."""
    car, track, _ = fitted
    return replace(car, brake_force=14.0, pedal=0.8), track


@pytest.fixture
def evidence(fits):
    return Evidence(lap_noise=0.12, unseen_errors=[0.05, -0.1], axle_fits=fits)


def ask(weak, aero_map, evidence, limits=BRAKES):
    car, track = weak
    return recommend(car, aero_map, track, limits, evidence, maps=8)


def test_a_real_gain_is_suggested(weak, aero_map, evidence):
    advice = ask(weak, aero_map, evidence)
    assert advice.test_it, advice.reasons
    assert advice.change.brake_force > 0.2 and advice.gain > 0.2


def test_no_when_the_gain_is_within_the_noise(weak, aero_map, evidence):
    advice = ask(weak, aero_map, replace(evidence, lap_noise=5.0))
    assert "below the 5.00 s" in advice.reasons[0]


def test_no_when_the_brakes_are_already_enough(weak, aero_map, evidence):
    car, track = weak
    advice = ask((replace(car, brake_force=40.0), track), aero_map, evidence)
    assert not advice.test_it and advice.change.is_nothing


def test_no_when_a_similar_setup_was_slower(weak, aero_map, evidence):
    best = ask(weak, aero_map, evidence).change
    near = Change(brake_force=best.brake_force - 0.03)
    advice = ask(weak, aero_map, replace(evidence, tested=[PastTest(near, -0.29)]))
    assert advice.reasons == ["a similar setup was already driven and was 0.29 s slower"]
    # A different setup being slower, or this one being faster, is no reason to refuse.
    other = [PastTest(Change(brake_force=0.05), -0.29), PastTest(near, 0.2)]
    assert ask(weak, aero_map, replace(evidence, tested=other)).test_it


@pytest.mark.parametrize(
    "errors, words", [([], "has not been checked"), ([0.1, 0.8], "0.80 s wrong")]
)
def test_no_without_a_passed_check_on_unseen_sessions(weak, aero_map, evidence, errors, words):
    advice = ask(weak, aero_map, replace(evidence, unseen_errors=errors))
    assert len(advice.reasons) == 1 and words in advice.reasons[0]


def test_no_outside_the_ride_heights_driven(weak, aero_map, evidence):
    advice = ask(weak, aero_map, evidence, Limits(front_height=(-30, -25)))
    assert any("not been driven" in r for r in advice.reasons)


def test_no_when_the_springs_are_fifteen_times_too_stiff(weak, aero_map, evidence, fits):
    front = fits["front"]
    wrong = replace(front, mm_per_load=front.mm_per_load / 15, mm_per_load_error=0.001,
                    downforce_g=front.downforce_g * 15)  # fmt: skip
    assert optimize.physics_problems({"front": wrong})
    assert not optimize.physics_problems(fits)
    assert not ask(weak, aero_map, replace(evidence, axle_fits=fits | {"front": wrong})).test_it


def test_nothing_to_search_is_an_error(weak, aero_map, evidence):
    with pytest.raises(ValueError, match="every limit is zero"):
        ask(weak, aero_map, evidence, Limits())
