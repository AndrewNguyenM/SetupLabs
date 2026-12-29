import json

import pytest
from test_app import ask, files, server  # noqa: F401, the fixture
from test_importers import INFO, garage_tree, ibt_session, write_garage, write_ibt

from setuplabs import guide, trial
from setuplabs.setups import Setting, from_nested, parse_value

HERE = "car=Test+GT3&track=Circuit+de+Spa"


def mclaren(**new):
    values = {"front": "4", "rear": "5", "wing": "10.5 degrees", "height": "86.3 mm"} | new
    return from_nested(
        {
            "Chassis": {
                "FrontBrakesLights": {
                    "ArbBlades": values["front"],
                    "CenterFrontSplitterHeight": "50.4 mm",
                },
                "LeftRear": {"RideHeight": values["height"]},
                "Rear": {"ArbBlades": values["rear"], "RearWingAngle": values["wing"]},
            },
            "Dampers": {"RearDampers": {"LowSpeedReboundDamping": "15 clicks"}},
        },
        car="McLaren 720S GT3 EVO",
        track="",
        name="",
    )


def test_every_suggestion_has_a_setting_and_a_source():
    ids = [f.id for _, places in guide.PROBLEMS.values() for _, fs in places.values() for f in fs]
    for name in ids:
        chosen = guide._FIXES[name]
        assert chosen.setting in guide._SETTINGS and chosen.sources
        assert all(source in guide.SOURCES for source in chosen.sources)


def test_targets_follow_the_car_s_own_numbers():
    car = mclaren()
    assert guide.fix(car, "wing -")["target"] == "9.5°"
    assert guide.fix(car, "rear bar -")["target"] == "4"
    # This car's damper numbers count down as damping goes up.
    assert guide.fix(car, "rear lsr +")["target"] == "13 clicks"
    # Its manual contradicts itself on the front bar, so no number is given.
    assert guide.fix(car, "front bar -")["target"] is None
    car.car = "Some other GT3"
    assert guide.fix(car, "rear bar -")["target"] is None
    assert "50.4 mm" in guide.fix(car, "rear height +")["warning"]


def test_each_place_gives_its_own_reason():
    slides = {p["id"]: p["fixes"] for p in guide.advice(mclaren())[1]["places"]}
    why = {
        k: next(f["why"] for f in v if f["id"] == "rear bar -")
        for k, v in slides.items()
        if k != "entry"
    }
    assert "traction" in why["exit"] and "traction" not in why["fast"]


def test_settings_a_car_lacks_are_not_suggested():
    names = {f["setting"] for p in guide.advice(mclaren()) for q in p["places"] for f in q["fixes"]}
    assert "Rear wing" in names and "Differential preload" not in names
    with pytest.raises(ValueError, match="doesn't have"):
        guide.fix(mclaren(), "preload +")


def test_only_the_change_itself_counts():
    base = mclaren()
    assert guide.made(base, mclaren(rear="4"), "rear bar -") is True
    assert guide.made(base, mclaren(rear="6"), "rear bar -") is False  # the wrong way
    assert guide.made(base, mclaren(rear="4", wing="9.5 degrees"), "rear bar -") is None
    assert guide.made(base, base, "rear bar -") is False


def drive(baseline_after=True):
    base, changed = mclaren(), mclaren(rear="4")
    runs = [
        trial.Run("1", base, [100.0, 100.1, 99.9, 100.0]),
        trial.Run("2", mclaren(wing="9.5 degrees"), [99.0] * 4),
        trial.Run("3", changed, [99.4, 99.5, 99.3, 99.4, 99.5, 99.3, 99.4, 99.4]),
    ]
    if baseline_after:
        runs.append(trial.Run("4", base, [100.0, 99.9, 100.1, 100.0]))
    return trial.judge(base, "rear bar -", runs)


def test_a_trial_needs_your_setup_on_both_sides():
    early = drive(baseline_after=False)
    assert early["verdict"] is None and not early["complete"]
    assert early["laps"] == {"before": 4, "change": 8, "after": 0}
    found = drive()
    assert found["complete"] and found["verdict"]["says"] == "faster"
    assert found["verdict"]["gain"] == pytest.approx(0.6, abs=0.05)
    assert [run["part"] for run in found["runs"]] == ["before", "other", "change", "after"]
    assert "wing" in found["runs"][1]["note"]


def test_comparing_with_a_garage_export(tmp_path):
    export = write_garage(tmp_path / "a.htm")
    stiff = write_garage(tmp_path / "b.htm", spring=("600 lbs/in", "700 lbs/in"))
    metric = write_garage(tmp_path / "c.htm", spring=("600 lbs/in", "105 N/mm"))
    assert guide.compare(export, stiff)["rows"] == [["Spring rate", "600 lbs/in", "700 lbs/in"]]
    assert guide.compare(export, metric) == {"rows": [], "otherUnits": 1, "missing": 0}
    with pytest.raises(ValueError, match="different car"):
        guide.compare(garage_tree(), export)


def test_a_trial_through_the_app(server, tmp_path):  # noqa: F811
    files(server)
    status, body = ask(server, "GET", f"/api/guide?{HERE}")
    found = json.loads(body)
    assert status == 200 and found["test"] is None
    fix = found["problems"][0]["places"][1]["fixes"][0]
    assert (fix["setting"], fix["now"], fix["tried"]) == ("Front anti-roll bar", "3", None)

    start = f"/api/test/start?{HERE}&fix=front+springs+-"
    assert ask(server, "POST", start, headers={})[0] == 403
    assert ask(server, "POST", start)[0] == 200
    assert ask(server, "POST", start)[0] == 404  # one at a time
    assert ask(server, "POST", f"/api/test/finish?{HERE}")[0] == 404  # nothing driven yet

    write_ibt(tmp_path / "telemetry" / "test_spa 2026-01-03 03-04-05.ibt", ibt_session(), INFO)
    assert json.loads(ask(server, "GET", f"/api/guide?{HERE}")[1]) == {"waiting": 1}
    files(server)
    test = json.loads(ask(server, "GET", f"/api/guide?{HERE}")[1])["test"]
    assert test["laps"] == {"before": 1, "change": 0, "after": 0}  # the older file is not in it
    assert ask(server, "POST", f"/api/test/drop?{HERE}")[0] == 200
    assert json.loads(ask(server, "GET", f"/api/guide?{HERE}")[1])["test"] is None


def test_garage_exports_can_be_added_but_sto_files_cannot(server, tmp_path):  # noqa: F811
    write_garage(tmp_path / "a.htm")
    page = (tmp_path / "a.htm").read_bytes()
    assert ask(server, "POST", "/api/files?name=shop.htm", page)[0] == 200
    assert ask(server, "POST", "/api/files?name=bad.htm", b"<html></html>")[0] == 400
    status, body = ask(server, "POST", "/api/files?name=shop.sto", page)
    assert status == 400 and "encrypts" in json.loads(body)["error"]
    assert files(server)["sheets"] == ["shop.htm"]
    assert parse_value("105 N/mm") == (105, "N/mm")


def test_a_finished_test_is_remembered(server, tmp_path):  # noqa: F811
    files(server)
    library = server.library
    car, track = "Test GT3", "Circuit de Spa"
    library.start_trial(car, track, "front springs -")
    library._progress = lambda test, runs: {
        "verdict": {"says": "slower", "gain": -0.4, "low": -0.6, "high": -0.2},
        "laps": {"before": 4, "change": 8, "after": 4},
        "other": None,
    }
    library.end_trial(car, track, keep=True)
    found = library.guide(car, track)
    assert found["test"] is None and found["done"][0]["result"]["says"] == "slower"
    fixes = found["problems"][0]["places"][1]["fixes"]
    assert next(f for f in fixes if f["id"] == "front springs -")["tried"]["says"] == "slower"


def whole(*runs):
    """A test of a whole setup, from (setup, lap times) in the order driven."""
    return trial.judge(mclaren(), None, [trial.Run(str(i), *run) for i, run in enumerate(runs)])


def test_a_whole_setup_is_judged_as_one_change():
    base, shop = mclaren(), mclaren(rear="3", front="2", wing="8.5 degrees")
    shop.name = "shop"
    slow, quick = [100.0, 100.1, 99.9, 100.0], [99.4, 99.5, 99.3, 99.4]
    found = whole((base, slow), (shop, quick), (shop, quick), (base, slow))
    assert found["complete"] and found["verdict"]["says"] == "faster"
    assert found["other"]["name"] == "shop" and found["other"]["fuel"] is None
    assert len(found["other"]["differences"]["rows"]) == 3


def test_a_third_setup_is_left_out():
    base, shop, tried = mclaren(), mclaren(rear="3", front="2"), mclaren(wing="9.5 degrees")
    laps = [100.0, 100.1, 99.9, 100.0]
    found = whole((base, laps), (tried, laps[:1]), (shop, laps), (shop, laps), (base, laps))
    assert [run["part"] for run in found["runs"]] == [
        "before",
        "other",
        "change",
        "change",
        "after",
    ]
    assert found["runs"][1]["note"] == "a third setup"
    assert whole((base, laps))["other"] is None and whole()["laps"]["before"] == 0


def test_different_fuel_is_pointed_out():
    def fuelled(litres, **new):
        setup = mclaren(**new)
        setup.settings.append(Setting("Chassis / Rear", "FuelLevel", f"{litres} L"))
        return setup

    def warning(litres):
        run = trial.Run("1", fuelled(litres, rear="3"), [100.0])
        return trial.judge(fuelled(40), None, [run])["other"]["fuel"]

    assert warning(41) is None and warning(100) == [40, 100]


def test_a_whole_setup_test_through_the_app(server, tmp_path):  # noqa: F811
    files(server)
    assert ask(server, "POST", f"/api/test/start?{HERE}&fix=whole")[0] == 200
    other = INFO.replace("ArbBlades: 3", "ArbBlades: 5")
    path = tmp_path / "telemetry" / "test_spa 2026-01-03 03-04-05.ibt"
    write_ibt(path, ibt_session(), other)
    files(server)
    test = json.loads(ask(server, "GET", f"/api/guide?{HERE}")[1])["test"]
    assert test["fix"] is None and test["laps"] == {"before": 0, "change": 1, "after": 0}
    assert test["other"]["differences"]["rows"]

    library = server.library
    verdict = {"says": "faster", "gain": 0.4, "low": 0.2, "high": 0.6}
    found = library._progress(library._open_trial("Test GT3", "Circuit de Spa"), [])
    other = {"name": "shop", "fuel": [40, 100], "differences": {}}
    library._progress = lambda test, runs: found | {"verdict": verdict, "other": other}
    library.end_trial("Test GT3", "Circuit de Spa", keep=True)
    (done,) = library.guide("Test GT3", "Circuit de Spa")["done"]
    assert (done["what"], done["name"], done["result"]["fuel"]) == (None, "shop", [40, 100])
