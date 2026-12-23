import struct

import numpy as np
import pytest

from setuplabs import garage61, ibt, setups, synthetic
from setuplabs.store import Store

LAP_ID = "01ABCDEFGHJKMNPQRSTVWXYZ00"

GARAGE = """<html><body><H2 align="center">iRacing.com Motorsport Simulations<br>
testcar setup: &lt;baseline&gt;<br>
track: spa</H2><br>
<H2><U>LEFT FRONT:</U></H2>
Starting pressure: <U>20.5 psi</U><br>Last temps O M I: <U>112F</U><br><U>113F</U><br><U>114F</U><br>
Shock defl: <U>1.070 in</U><br>of <U>1.969 in</U><br>Spring rate: <U>600 lbs/in</U><br>
Toe-in: <U>-1/32"</U><br>Spring perch offset: <U>5 x 1/16 in.</U><br><br>
<H2><U>REAR DIFF SPEC:</U></H2>
Drive/coast ramp angles: <U>45/55</U><br><br>
<H2><U>Notes:</U></H2>
Fast: but \xe9dgy
</body></html>"""


def write_garage(path, **swap):
    text = GARAGE
    for old, new in swap.values():
        assert old in text
        text = text.replace(old, new)
    path.write_bytes(text.encode("latin-1"))
    return setups.load_html(path)


def test_garage_export(tmp_path):
    setup = write_garage(tmp_path / "a.htm")
    assert (setup.car, setup.name, setup.track) == ("testcar", "baseline", "spa")
    assert setup.get("LEFT FRONT", "Last temps O M I [3]").text == "114F"
    assert setup.get("LEFT FRONT", "Shock defl (max)").number == 1.969
    assert (setup.get("LEFT FRONT", "Spring rate").number, setup.settings[-1].text) == (
        600,
        "45/55",
    )
    assert setup.settings[-1].number is None
    assert setup.get("LEFT FRONT", "Toe-in").number == -1 / 32
    assert setup.get("LEFT FRONT", "Spring perch offset").number == 5 / 16


def test_setup_id_ignores_readings_but_not_settings(tmp_path):
    base = write_garage(tmp_path / "a.htm")
    hot = write_garage(tmp_path / "b.htm", temps=("112F", "180F"))
    stiff = write_garage(tmp_path / "c.htm", spring=("600 lbs", "700 lbs"))
    assert base.setup_id == hot.setup_id != stiff.setup_id
    assert base.diff(stiff) == [("LEFT FRONT", "Spring rate", "600 lbs/in", "700 lbs/in")]


def test_other_html_is_rejected(tmp_path):
    (tmp_path / "x.htm").write_text("<html><h2>Hello</h2></html>")
    with pytest.raises(ValueError, match="garage export"):
        setups.load_html(tmp_path / "x.htm")


def test_garage61_csv(tmp_path):
    lap = synthetic.lap()
    minutes, seconds = divmod(lap.lap_time, 60)
    time = f"{int(minutes):02d}.{seconds:06.3f}"
    path = (
        tmp_path / f"Garage 61 - A Driver - Some GT3 EVO - A Track - Long - {time} - {LAP_ID}.csv"
    )
    # A first row that still belongs to the lap before, as in real exports.
    data = lap.data.copy()
    data.loc[0, "LapDistPct"] = 0.9999
    data.to_csv(path, index=False)
    got = garage61.load(path)
    assert (got.car, got.track, got.lap_id) == ("Some GT3 EVO", "A Track - Long", LAP_ID)
    assert got.lap_time == pytest.approx(lap.lap_time, abs=0.001)
    assert len(got.data) == len(data) - 1
    assert got.clean and got.has_suspension


def test_garage61_name_with_underscores_and_a_lost_accent():
    name = f"0-Garage_61_-_A_-_Car_X_-_Nu_rburgring_GP_-_01.36.251_-_{LAP_ID}.csv"
    info = garage61.parse_name(name)
    assert (info["track"], info["lap_time"]) == ("Nürburgring GP", pytest.approx(96.251))


def write_ibt(path, columns: dict, info: str):
    """Writes the documented .ibt layout, with one array channel the reader must skip."""
    codes = {"f": (4, "<f4"), "d": (5, "<f8"), "i": (2, "<i4"), "b": (1, "?")}
    dtype, headers, offset = [], b"", 0
    for name, values in [*columns.items(), ("Fast_ST", None)]:
        code, fmt = codes[
            "f" if values is None else values.dtype.kind if values.dtype != "f4" else "f"
        ]
        if values is not None and values.dtype == "f8":
            code, fmt = codes["d"]
        count = 6 if values is None else 1
        headers += struct.pack(
            "<3i?3x32s64s32s", code, offset, count, False, name.encode(), b"", b""
        )
        dtype.append((name, fmt, count) if count > 1 else (name, fmt))
        offset += np.dtype(fmt).itemsize * count
    n = len(next(iter(columns.values())))
    rows = np.zeros(n, np.dtype(dtype))
    for name, values in columns.items():
        rows[name] = values
    text = info.encode("cp1252") + b"\0"
    info_at = 144 + len(headers)
    head = struct.pack("<12i", 2, 1, 60, 0, len(text), info_at, len(dtype), 144, 1, offset, 0, 0)
    head += struct.pack("<4i", 0, info_at + len(text), 0, 0) + bytes(48)
    head += struct.pack("<Qddii", 0, 0.0, 0.0, 0, 0)
    path.write_bytes(head + headers + text + rows.tobytes())


INFO = """---
WeekendInfo:
 TrackDisplayName: Circuit de Spa
 TrackAirTemp: 20.00 C

DriverInfo:
 DriverCarIdx: 7
 DriverSetupName: base.sto
 Drivers:
 - CarIdx: 3
   UserName: "broken: 'yaml
   CarScreenName: Other Car
 - CarIdx: 7
   UserName: José, [x
   CarScreenName: Test GT3

CarSetup:
 UpdateCount: 3
 Chassis:
  Front:
   ArbBlades: 3
   ToeIn: -1/16 in
  LeftFront:
   SpringRate: 200 N/mm
...
"""


def ibt_session():
    """End of an out-lap, two whole laps, the start of a third."""
    pct = np.arange(0.5, 3.4, 0.0013) % 1
    lap = np.floor(np.arange(0.5, 3.4, 0.0013)).astype("i4")
    n = len(pct)
    data = {name: np.zeros(n, "f4") for name in ("Brake", "Throttle", "LatAccel", "LongAccel")}
    data |= {
        "SessionTime": np.arange(n) / 60, "LapDistPct": pct.astype("f4"), "Lap": lap,
        "Speed": np.full(n, 50, "f4"), "VertAccel": np.full(n, 9.81, "f4"),
        "OnPitRoad": lap == 0, "PlayerTrackSurface": np.where((lap == 2) & (pct > 0.5), 0, 3).astype("i4"),
        "FuelLevel": np.linspace(50, 40, n).astype("f4"),
    }  # fmt: skip
    return data


def test_ibt(tmp_path):
    write_ibt(tmp_path / "s.ibt", ibt_session(), INFO)
    file = ibt.load(tmp_path / "s.ibt")
    assert (file.car, file.track, file.rate) == ("Test GT3", "Circuit de Spa", 60)
    assert "Fast_ST" not in file.data
    assert file.setup.name == "base.sto"
    assert file.setup.get("Chassis / LeftFront", "SpringRate").number == 200
    assert file.setup.get("Chassis / Front", "ToeIn").number == -1 / 16
    laps = file.laps()
    assert [lap.lap_number for lap in laps] == [1, 2]
    # Better than the 1/60 s between samples.
    assert [lap.lap_time for lap in laps] == pytest.approx([1 / 0.0013 / 60] * 2, abs=0.001)
    assert [lap.clean for lap in laps] == [True, False]
    assert laps[0].extra["fuel_l"] < 50


def test_ibt_rejects_other_files(tmp_path):
    (tmp_path / "x.ibt").write_bytes(b"hello" * 100)
    with pytest.raises(ValueError, match="not an .ibt"):
        ibt.load(tmp_path / "x.ibt")


def test_store_keeps_unlinked_laps_out_of_training(tmp_path):
    store = Store(tmp_path / "new" / "db.sqlite")
    setup = write_garage(tmp_path / "a.htm")
    sid = store.add_setup(setup)
    assert store.add_setup(setup) == sid
    store.add_run("r1", sid, "testcar", "spa", purpose="race")
    store.add_run("r1", None, "testcar", "spa", start_fuel_l=60)  # adding detail keeps the setup
    store.add_lap(synthetic.lap(run_id="r1"), "manual")
    store.add_lap(synthetic.lap(run_id="", number=2))
    assert len(store.laps()) == 2
    (linked,) = store.laps(linked_only=True)
    assert linked["setup_id"] == sid and linked["summary"]["top_speed_kmh"] > 200
    with pytest.raises(ValueError, match="no setup"):
        store.add_run("r2", "missing", "testcar", "spa")
