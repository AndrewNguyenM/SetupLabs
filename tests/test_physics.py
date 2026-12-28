from dataclasses import replace

import numpy as np
import pytest

from setuplabs import aero, grip, synthetic
from setuplabs.lapsim import AeroTable, Change, lap_error, simulate
from setuplabs.track import from_lap, from_laps


def test_spring_calibration_is_recovered(fits):
    for axle, fit in fits.items():
        assert fit.mm_per_load == pytest.approx(synthetic.SPRING[axle], rel=0.06)
        assert abs(fit.mm_per_load - synthetic.SPRING[axle]) < 2 * fit.mm_per_load_error


def test_aero_map_matches_the_hidden_one(aero_map):
    truth = synthetic.lift(aero_map.points[:, 0], aero_map.points[:, 1])
    guess = aero_map.predict(aero_map.points)
    for axle, real in zip(aero.AXLES, truth, strict=True):
        assert np.mean(np.abs(guess[axle][0] / real - 1)) < 0.04


def test_aero_map_is_less_sure_away_from_the_data(aero_map):
    centre = aero_map.points.mean(axis=0)
    far = centre + [40, 40]
    sd = aero_map.predict(np.array([centre, far]))["front"][1]
    assert sd[1] > 1.5 * sd[0]
    assert list(aero_map.supported(np.array([aero_map.points[0], far]))) == [True, False]


def test_normal_laps_do_not_separate_the_ride_heights(sweep, fits):
    normal = [lap for lap in sweep if lap.run_id == "base"]
    assert aero.independent_spread(aero.collect(normal, fits)["rh"]) < 6
    assert aero.independent_spread(aero.collect(sweep, fits)["rh"]) > 10


def test_ride_height_at_rest_and_sink(sweep, fits):
    sink, rest = aero.fit_ride_height(sweep, fits, "front")
    assert sink == pytest.approx(synthetic.CAR.front_sink, rel=0.08)
    assert rest["high-high"] - rest["low-low"] == pytest.approx(12, abs=1)


def test_simulator_reproduces_a_lap_it_has_not_seen(fitted):
    car, track, table = fitted
    error, speed = lap_error(car, table, track, synthetic.lap(seed=77))
    assert abs(error) < 0.1 and speed < 1


def test_simulator_moves_the_right_way():
    track, table = synthetic.track(), synthetic.aero_table()

    def time(**kw):
        return simulate(replace(synthetic.CAR, **kw), table, track).lap_time

    base = time()
    assert time(power=synthetic.CAR.power * 1.1) < base
    assert time(grip=synthetic.CAR.grip * 1.05) < base
    assert time(drag=synthetic.CAR.drag * 1.2) > base
    assert time(brake_force=12) > base


def test_simulated_speed_respects_the_tyres():
    track, table, car = synthetic.track(), synthetic.aero_table(), synthetic.CAR
    v = simulate(car, table, track).v
    in_corner = track.curvature > 1 / 150
    no_downforce_limit = np.sqrt(car.grip * 9.81 / track.curvature[in_corner])
    assert (v[in_corner] < 1.6 * no_downforce_limit).all()
    # The compression at 1900 m adds load, the crest after it takes load away.
    assert track.dip.max() > 0 > track.dip.min()


def test_track_from_telemetry():
    real = synthetic.track()
    got = from_lap(synthetic.lap())
    assert got.s[-1] == pytest.approx(real.s[-1], abs=15)
    want = np.interp(got.s, real.s, real.dip)
    assert np.corrcoef(got.dip, want)[0, 1] > 0.85


def test_stiffer_springs_sink_less_but_never_below_the_tyre():
    car = Change(front_spring=0.5).apply(synthetic.CAR)
    assert synthetic.CAR.tyre_sink_share * synthetic.CAR.front_sink < car.front_sink
    assert car.front_sink < synthetic.CAR.front_sink


def test_weak_brakes_are_spotted_and_good_ones_are_not():
    weak = grip.brake_report([synthetic.lap(car=replace(synthetic.CAR, brake_force=15, pedal=0.8))])
    good = grip.brake_report([synthetic.lap(car=replace(synthetic.CAR, brake_force=30, pedal=1.0))])
    assert weak.decel_per_pedal == pytest.approx(15, rel=0.1)
    assert weak.pedal_for_full_grip > 1 and "Smaller master cylinders" in weak.finding
    assert "not holding" in good.finding


def test_abs_in_a_straight_line_means_the_tyres_are_the_limit():
    lap = synthetic.lap(car=replace(synthetic.CAR, brake_force=15, pedal=0.8))
    hard = lap.data["Brake"] > 0.7
    lap.data.loc[hard & (np.arange(len(hard)) % 4 == 0), "ABSActive"] = True
    report = grip.brake_report([lap])
    assert report.stops_on_abs > 0.5 and "tyres are at their limit" in report.finding


def test_abs_in_few_stops_points_at_the_driver_not_the_brakes():
    lap = synthetic.lap(car=replace(synthetic.CAR, brake_force=15, pedal=0.8))
    first = lap.data["LapDistPct"] < 0.2
    lap.data.loc[(lap.data["Brake"] > 0.7) & first, "ABSActive"] = True
    report = grip.brake_report([lap])
    assert 0 < report.stops_on_abs < 0.5 and "strong enough" in report.finding


def test_springs_are_shared_across_setups_fuel_and_air():
    """The pooled fit has to undo known differences instead of blaming the springs for them."""
    laps = []
    for i, (height, rate) in enumerate([(0, 200.0), (5, 200.0), (0, 220.0), (5, 220.0)]):
        lap = synthetic.lap(Change(front_height=height), f"r{i}", seed=i)
        lap.data[["LFshockDefl", "RFshockDefl"]] *= 200.0 / rate
        lap.springs = {"front": rate}
        laps.append(lap)
    fit = aero.fit_axle(laps, "front")
    assert fit.spring_rate == 210
    assert fit.mm_per_load == pytest.approx(synthetic.SPRING["front"] * 200 / 210, rel=0.05)


def test_sampled_maps_differ_but_stay_near_the_mean(aero_map):
    tables = AeroTable.samples(aero_map, 5)
    centre = aero_map.points.mean(axis=0)
    values = [t.lift(centre[:1], centre[1:])[0].item() for t in tables]
    mean = AeroTable.from_map(aero_map).lift(centre[:1], centre[1:])[0].item()
    assert np.std(values) > 0 and np.mean(values) == pytest.approx(mean, rel=0.1)


def test_one_odd_lap_does_not_bend_the_track():
    laps = [synthetic.lap(number=i, seed=i) for i in range(6)]
    odd = laps[0].data["LapDistPct"].between(0.45, 0.48)
    laps[0].data.loc[odd, "LatAccel"] *= 1.8  # a slide in the corner at 2,300 m
    laps[0].lap_time -= 1  # and it was the quickest, so it is the one a single lap would use
    real = synthetic.track()

    def error(track):
        near = (track.s > 2200) & (track.s < 2400)
        return np.abs(track.curvature - np.interp(track.s, real.s, real.curvature))[near].mean()

    assert error(from_laps(laps)) < error(from_lap(laps[0])) / 3
    assert len(from_laps(laps[:1]).s) == len(from_lap(laps[0]).s)
