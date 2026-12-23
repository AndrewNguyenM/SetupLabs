import numpy as np
import pytest

from setuplabs import noise


def test_noise_ignores_a_steady_trend():
    rng = np.random.default_rng(1)
    runs = [list(100 + 0.05 * np.arange(200) + rng.normal(0, 0.2, 200)) for _ in range(2)]
    result = noise.measure(runs)
    assert result.sd == pytest.approx(0.2, abs=0.02)
    assert result.smallest_visible_gain(8) > result.smallest_visible_gain(32)


def test_driver_improvement_is_not_credited_to_the_setup():
    rng = np.random.default_rng(2)
    drift = -0.04 * np.arange(24)  # getting quicker all evening
    times = 100 + drift + rng.normal(0, 0.05, 24)
    runs = [("baseline", times[:8]), ("change", times[8:16]), ("baseline", times[16:])]
    result = noise.compare_runs(runs)
    assert result.verdict == "no clear difference"
    # A plain before/after average would have claimed about 0.3 s.
    assert times[:8].mean() - times[8:16].mean() > 0.25


def test_a_real_gain_is_found():
    rng = np.random.default_rng(3)
    times = 100 + rng.normal(0, 0.05, 24)
    times[8:16] -= 0.3
    runs = [("baseline", times[:8]), ("change", times[8:16]), ("baseline", times[16:])]
    result = noise.compare_runs(runs)
    assert result.verdict == "faster" and result.low < 0.3 < result.high


def test_no_baseline_afterwards_is_refused():
    with pytest.raises(ValueError, match="before and after"):
        noise.compare_runs([("baseline", [100, 100, 100]), ("change", [99, 99, 99])])


def test_scores():
    assert noise.single_lap_score([101, 100.2, 100.9]) == 100.2
    assert noise.race_score([100, 100.1, 100.2]) == pytest.approx(
        {"mean": 100.1, "drop_off_per_lap": 0.1}
    )
