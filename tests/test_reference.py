import io
import json

import numpy as np
import pytest

from setuplabs import garage61, reference, report, results, synthetic
from setuplabs.library import Library

LAP_ID = "01M9537YK78DEM0TTSK4CGX3Z1"


@pytest.fixture(scope="module")
def mine():
    laps = [synthetic.lap(number=i, seed=i, pace=0.97) for i in range(4)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(report, "IDEAS", {})
        study = report.study(laps, "Synthetic circuit", exact=True)
    return json.loads(json.dumps(results.payload(study), allow_nan=False))


def against(mine, lap):
    drawn = results.trace(lap, len(mine["laps"][0]["clock"]))
    return reference.compare(mine, lap, drawn)


def test_a_quicker_lap_shows_where_it_gains(mine):
    quick = synthetic.lap(seed=9)
    found = json.loads(json.dumps(against(mine, quick), allow_nan=False))
    usual = np.median([lap["time"] for lap in mine["laps"]])
    assert found["gap"] == pytest.approx(usual - quick.lap_time, abs=0.05) and found["gap"] > 0.5
    assert sum(c["gap"] for c in found["corners"]) == pytest.approx(found["gap"])
    for corner in found["corners"]:
        assert corner["gap"] > 0
        assert corner["theirs"]["slowest"] > corner["mine"]["slowest"]


def test_your_own_lap_against_itself_is_level(mine):
    own = synthetic.lap(number=1, seed=1, pace=0.97)
    found = against(mine, own)
    assert all(abs(c["gap"]) < 0.05 for c in found["corners"])
    for corner in found["corners"]:
        assert corner["theirs"]["brake"] == pytest.approx(corner["mine"]["brake"], abs=5)


def test_the_track_has_to_match_by_name_and_length():
    lap = synthetic.lap()
    length = float(lap.distance()[-1])
    lap.track = "Fuji International Speedway No Chicane"
    assert reference.same_track(lap, "Fuji Speedway", length * 1.003)
    assert not reference.same_track(lap, "Fuji Speedway", length * 1.03)
    assert not reference.same_track(lap, "Suzuka International Racing Course", length)
    lap.track = "Autódromo José Carlos Pace"
    assert reference.same_track(lap, "Autodromo Jose Carlos Pace", length)


def test_added_laps_are_checked_and_offered(mine, tmp_path, monkeypatch):
    library = Library(tmp_path / "telemetry", tmp_path / "home")
    monkeypatch.setattr(library, "result", lambda car, track: {"state": "ready", "result": mine})

    def add(name, content):
        return library.add(name, io.BytesIO(content), len(content))

    lap = synthetic.lap(seed=9)
    minutes, seconds = divmod(lap.lap_time, 60)
    end = f"{int(minutes):02d}.{seconds:06.3f} - {LAP_ID}.csv"
    data = lap.data.to_csv(index=False).encode()
    name = f"Garage 61 - Bo Li - Synthetic GT3 - Synthetic International - {end}"
    assert add(name, data)["lap"]
    add(f"Garage 61 - Bo Li - Other GT3 - Synthetic International - {end}", data)
    (offered,) = library.references("Synthetic GT3", "Synthetic circuit")
    assert (offered["name"], offered["driver"]) == (name, "Bo Li")
    assert library.reference("Synthetic GT3", "Synthetic circuit", name)["gap"] > 0.5
    with pytest.raises(ValueError, match="no longer"):
        library.reference("Synthetic GT3", "Synthetic circuit", "../files.json")

    lap.data.loc[50, "Speed"] = np.nan
    for bad, content, why in (
        ("my lap.csv", data, "renamed"),
        (name, b"a,b\n1,2\n", "Garage 61"),
        (name, lap.data.to_csv(index=False).encode(), "gaps"),
    ):
        with pytest.raises(ValueError, match=why):
            add(bad, content)
    assert garage61.load(library.others / name).data["Speed"].notna().all()  # the good one stays


def test_nothing_to_compare_before_the_analysis(tmp_path, monkeypatch):
    library = Library(tmp_path / "telemetry", tmp_path / "home")
    monkeypatch.setattr(library, "result", lambda car, track: {"state": "new"})
    with pytest.raises(ValueError, match="Analyze"):
        library.references("Synthetic GT3", "Synthetic circuit")
