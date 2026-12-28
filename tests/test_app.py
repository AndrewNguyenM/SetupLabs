import http.client
import json
import threading
import time
from urllib.parse import urlencode

import numpy as np
import pandas as pd
import pytest
from test_importers import INFO, ibt_session, write_ibt

from setuplabs import report, results, synthetic
from setuplabs.app import Server
from setuplabs.corners import find_losses
from setuplabs.lapsim import Change
from setuplabs.library import Library
from setuplabs.setups import from_nested

OURS = {"X-SetupLabs": "1"}


@pytest.fixture
def server(tmp_path):
    folder = tmp_path / "telemetry"
    folder.mkdir()
    write_ibt(folder / "test_spa 2026-01-02 03-04-05.ibt", ibt_session(), INFO)
    server = Server(Library(folder, tmp_path / "home", quiet=0), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server, method, path, body=None, headers=OURS):
    link = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    link.request(method, path, body, headers)
    answer = link.getresponse()
    return answer.status, answer.read()


def until(check, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.02)
    raise AssertionError("it took too long")


def files(server):
    def finished():
        found = json.loads(ask(server, "GET", "/api/files")[1])
        return found if not found["waiting"] else None

    return until(finished)


def test_from_a_folder_of_files_to_a_result(server):
    (file,) = files(server)["files"]
    assert (file["car"], file["track"], file["when"]) == (
        "Test GT3",
        "Circuit de Spa",
        "Jan 2, 03:04",
    )
    assert (file["laps"], file["usable"], file["error"]) == (2, 1, "")
    path = "/api/result?" + urlencode({"car": "Test GT3", "track": "Circuit de Spa"})
    assert json.loads(ask(server, "GET", path)[1])["state"] == "new"  # looking starts nothing
    ask(server, "POST", path)

    def finished():
        answer = json.loads(ask(server, "GET", path)[1])
        assert answer["state"] != "failed", answer
        return answer["result"] if answer["state"] == "ready" else None

    result = until(finished)
    # One lap is enough to draw, but not to judge a setup.
    assert len(result["laps"]) == 1 and result["ideas"] == []
    assert "at least 3 clean laps" in result["problem"]
    assert ["Spring rate", "200 N/mm", "250 N/mm"] in result["garage"]["axles"]


def test_only_the_app_itself_is_answered(server):
    assert ask(server, "GET", "/")[0] == 200
    assert ask(server, "GET", "/", headers={"Host": "evil.example"})[0] == 403
    assert ask(server, "POST", "/api/files?name=a.ibt", b"x", headers={})[0] == 403
    for path in ("/../app.py", "/%2e%2e/app.py", "/missing.js", "/api/other"):
        assert ask(server, "GET", path)[0] == 404


def test_added_files_are_checked_and_kept_inside_the_folder(server, tmp_path):
    good = (tmp_path / "telemetry" / "test_spa 2026-01-02 03-04-05.ibt").read_bytes()
    status, body = ask(server, "POST", "/api/files?name=..%2F..%2Fnew.ibt", good)
    assert status == 200 and json.loads(body)["name"] == "new.ibt"
    for name, content in (
        ("junk.ibt", b"hello" * 100),
        ("setup.sto", good),
        ("cut.ibt", good[:60]),
    ):
        status, body = ask(server, "POST", f"/api/files?name={name}", content)
        assert status == 400 and json.loads(body)["error"]
    assert [p.name for p in (tmp_path / "home" / "added").iterdir()] == ["new.ibt"]
    assert len(files(server)["files"]) == 2


def test_a_damaged_file_does_not_hide_the_others(server, tmp_path):
    (tmp_path / "telemetry" / "bad.ibt").write_bytes(b"hello" * 100)
    found = {f["name"]: f["error"] for f in files(server)["files"]}
    assert len(found) == 2 and "not an .ibt" in found["bad.ibt"]


@pytest.fixture(scope="module")
def drawn():
    """A study of made-up laps where the ABS works in the first stop of the second lap."""
    laps = [synthetic.lap(run_id=r, number=i, lap_noise=0.05, seed=i) for i, r in enumerate("aaab")]
    pedal = laps[1].channel("Brake") > 0.1
    first = np.flatnonzero(pedal)[0]
    laps[1].data["ABSActive"] = np.arange(len(pedal)) == first + 10
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(report, "IDEAS", {"Master cylinders": report.IDEAS["Master cylinders"]})
        study = report.study(laps, "Synthetic circuit", exact=True)
    return study, json.loads(json.dumps(results.payload(study), allow_nan=False))


def test_every_lap_and_zone_can_be_drawn(drawn):
    study, found = drawn
    assert found["problem"] is None and found["map"] is None and found["garage"] is None
    lengths = {len(lap[key]) for lap in found["laps"] for key in ("clock", "speed", "brake")}
    assert len(lengths) == 1
    best = found["laps"][found["best"]]
    assert best["time"] == min(lap["time"] for lap in found["laps"]) == study.best.lap_time
    assert all(np.diff(lap["clock"]).min() >= 0 for lap in found["laps"])
    assert [len(zone["pedal"]) for zone in found["zones"]] == [4] * len(found["zones"])
    assert all(zone["count"] == 4 for zone in found["zones"])
    assert found["stops"]["count"] == 4 * len(found["zones"]) + found["stops"]["elsewhere"]
    assert len(found["losses"]["corners"][0]["laps"]) == 4
    assert len(found["driving"]["corners"]) == len(found["losses"]["corners"])
    for corner, coached in zip(
        found["losses"]["corners"], found["driving"]["corners"], strict=True
    ):
        assert len(coached["points"]) == 4
        assert all(corner["from"] <= p["slow"] <= corner["to"] for p in coached["points"])
    # One sample of ABS is shorter than the plot's spacing and must still show.
    hits = [(zone["hits"], sum(map(any, zone["abs"]))) for zone in found["zones"]]
    assert hits[0] == (1, 1) and set(hits[1:]) == {(0, 0)}


def test_losses_are_measured_against_the_best_clean_pass():
    laps = [synthetic.lap(number=i, seed=i) for i in range(4)]
    slow = laps[1].data["LapDistPct"].between(0.61, 0.62)  # beside the corner at 0.63
    dawdle = laps[1].data[slow]
    laps[1].data = pd.concat([laps[1].data[: slow.idxmax()], dawdle, laps[1].data[slow.idxmax() :]])
    laps[1].data = laps[1].data.sort_values("LapDistPct", ignore_index=True)
    extra = len(dawdle) / laps[1].rate
    laps[1].lap_time += extra
    found = find_losses(laps)
    assert [c.start for c in found.corners[1:]] == [c.end for c in found.corners[:-1]]
    assert found.corners[0].start == 0 and found.corners[-1].end == 1
    where = next(c for c in found.corners if c.start < 0.615 < c.end)
    assert where.losses[1] == pytest.approx(extra, abs=0.03)
    assert where.typical < 0.03 and sum(c.losses[1] for c in found.corners) == pytest.approx(
        extra, abs=0.1
    )
    assert found.ideal == pytest.approx(min(lap.lap_time for lap in laps), abs=0.05)

    # A lap that ran wide can't be the one to copy.
    first = laps[where.quickest]
    first.data.loc[
        first.data["LapDistPct"].between(where.start + 0.01, where.end), "PositionType"
    ] = 0
    again = next(c for c in find_losses(laps).corners if c.start == where.start)
    assert again.wide[where.quickest] and again.quickest != where.quickest
    assert find_losses(laps[:2]) is None


def test_checks_and_reasons_agree(drawn):
    (advice,) = drawn[0].ideas.values()
    assert advice.reasons == [r for check in advice.checks for r in check.reasons]
    assert all(bool(check.reasons) == (check.passed is False) for check in advice.checks)


def test_garage_sheet_puts_each_setting_on_its_axle():
    tree = {
        "Tires": {"LeftFront": {"StartingPressure": "159 kPa"}, "RightFront": {"StartingPressure": "160 kPa"}},
        "Chassis": {
            "FrontBrakes": {"FrontMasterCyl": "17.8 mm", "RearMasterCyl": "19.1 mm", "ArbBlades": "4"},
            "LeftFront": {"RideHeight": "60.0 mm", "Camber": "-4.0 deg", "CornerWeight": "3000 N"},
            "LeftRear": {"RideHeight": "85.0 mm"},
            "InCar": {"AbsSetting": "3 (ABS)"},
        },
    }  # fmt: skip
    found = results.garage(from_nested(tree, car="x", track="y", name="z"), {"Ride height": None})
    assert found == {
        "judged": [["Ride height", "60.0 mm", "85.0 mm"]],
        "axles": [
            ["Starting pressure", "159 kPa / 160 kPa", ""],
            ["Master cylinder", "17.8 mm", "19.1 mm"],
            ["Anti-roll bar blades", "4", ""],
            ["Camber", "−4.0°", ""],
        ],
        "car": [["ABS setting", "3"]],
    }


def test_changes_in_words():
    words = results.describe(Change(front_height=-4.93, rear_height=2, brake_force=0.1))
    assert (
        words
        == "front 4.9 mm lower, rear 2 mm higher, 10% more brake force from smaller master cylinders"
    )
    assert results.describe(Change()) == ""


def test_run_names_without_a_date_are_kept():
    assert results.run_label("mclaren_fuji 2026-12-05 20-48-09") == "Dec 5, 20:48"
    assert results.run_label("my run") == "my run"
