"""Reads iRacing .ibt telemetry: every lap in the file and the setup they were driven on.

The byte layout follows iRacing's SDK header as implemented by the open-source pyirsdk.
Checked on 33 files recorded by iRacing in late 2026.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .lap import (
    BASIC_CHANNELS,
    ON_TRACK,
    REFERENCE_AIR,
    REFERENCE_FUEL_L,
    SUSPENSION_CHANNELS,
    Lap,
)
from .setups import Setup, from_nested

_TYPES = {0: "S1", 1: "?", 2: "<i4", 3: "<u4", 4: "<f4", 5: "<f8"}
_VAR_HEADER_SIZE = 144
# iRacing's names for channels that Garage61 calls something else.
_ALIASES = {"BrakeABSactive": "ABSActive", "PlayerTrackSurface": "PositionType"}

# Everything the analysis reads. Loading only these keeps a folder of long files in memory.
ANALYSIS_CHANNELS = frozenset(BASIC_CHANNELS + SUSPENSION_CHANNELS) | {
    "SessionTime", "Lap", "OnPitRoad", "PositionType", "ABSActive", "FuelLevel", "AirDensity",
    "Alt", "Lat", "Lon", "WindVel", "WindDir", "YawNorth",
}  # fmt: skip
_WING_NAMES = ("RearWingAngle", "WingAngle", "WingSetting")  # each car has one of these


@dataclass
class IbtFile:
    data: pd.DataFrame
    rate: float
    setup: Setup | None
    car: str
    track: str
    source: str
    fuel_density: float = 0.75  # kg per litre

    def laps(self) -> list[Lap]:
        """Complete laps only: the out-lap and an unfinished last lap are dropped."""
        d = self.data
        pct = d["LapDistPct"].to_numpy(dtype=float)
        time = d["SessionTime"].to_numpy(dtype=float)
        starts = np.flatnonzero((pct[:-1] > 0.9) & (pct[1:] < 0.1)) + 1
        # The line is crossed between two samples, so interpolate the exact moment.
        before = 1 - pct[starts - 1]
        share = before / np.maximum(before + pct[starts], 1e-9)
        crossing = time[starts - 1] + share * (time[starts] - time[starts - 1])

        laps = []
        for i in range(len(starts) - 1):
            part = d.iloc[starts[i] : starts[i + 1]].reset_index(drop=True)
            p = part["LapDistPct"].to_numpy()
            if np.abs(np.diff(p)).max(initial=0) > 0.05:  # a reset to the pits, not a lap
                continue
            clean = True
            if "OnPitRoad" in part:
                clean &= not part["OnPitRoad"].any()
            if "PositionType" in part:
                clean &= bool((part["PositionType"] == ON_TRACK).all())
            number = int(part["Lap"].iloc[len(part) // 2]) if "Lap" in part else i + 1
            fuel = float(part["FuelLevel"].iloc[0]) if "FuelLevel" in part else None
            laps.append(
                Lap(
                    part,
                    lap_time=float(crossing[i + 1] - crossing[i]),
                    car=self.car,
                    track=self.track,
                    lap_id=f"{Path(self.source).stem}#{number}",
                    run_id=Path(self.source).stem,
                    lap_number=number,
                    rate=self.rate,
                    clean=clean,
                    source=self.source,
                    **self._conditions(part, fuel),
                    extra={} if fuel is None else {"fuel_l": fuel},
                )
            )
        return laps

    def _conditions(self, part: pd.DataFrame, fuel: float | None) -> dict:
        out = {}
        if "AirDensity" in part:
            out["air"] = float(part["AirDensity"].median()) / REFERENCE_AIR
        if not self.setup:
            return out
        out["setup_id"] = self.setup.setup_id
        out["springs"] = {
            axle: rate
            for axle, corner in (("front", "LeftFront"), ("rear", "LeftRear"))
            if (rate := self.setup.number(corner, "SpringRate")) is not None
        }
        out["wing"] = next(
            (w for n in _WING_NAMES if (w := self.setup.number("Rear", n)) is not None), None
        )
        weights = [
            self.setup.number(corner, "CornerWeight")
            for corner in ("LeftFront", "RightFront", "LeftRear", "RightRear")
        ]
        if fuel is not None and None not in weights:
            burnt = (REFERENCE_FUEL_L - fuel) * self.fuel_density
            out["front_share"] = (weights[0] + weights[1]) / sum(weights)
            out["mass"] = 1 - burnt / (sum(weights) / 9.81)
        return out


def load(path: str | Path, channels: frozenset[str] | None = None) -> IbtFile:
    """Reads one file. `channels` limits which columns are kept, by their names in `Lap`."""
    raw = Path(path).read_bytes()
    if len(raw) < 144:
        raise ValueError(f"{Path(path).name} is too short to be an .ibt file")
    head = struct.unpack_from("<10i", raw, 0)
    _, _, rate, _, info_len, info_at, n_vars, vars_at, _, row_len = head
    data_at = struct.unpack_from("<i", raw, 52)[0]
    if not (0 < rate <= 1000 and 0 < n_vars < 5000 and row_len > 0 and 0 < data_at <= len(raw)):
        raise ValueError(f"{Path(path).name} is not an .ibt file")

    names, formats, offsets = [], [], []
    for i in range(n_vars):
        kind, offset, count = struct.unpack_from("<3i", raw, vars_at + i * _VAR_HEADER_SIZE)
        name_at = vars_at + i * _VAR_HEADER_SIZE + 16
        name = raw[name_at : name_at + 32].split(b"\0")[0].decode("latin-1")
        if count == 1:  # the high-rate array channels are not used
            names.append(name)
            formats.append(_TYPES[kind])
            offsets.append(offset)
    row = np.dtype({"names": names, "formats": formats, "offsets": offsets, "itemsize": row_len})
    # Count the rows from the file size: the header's own count is wrong after a crash.
    rows = np.frombuffer(raw, row, count=(len(raw) - data_at) // row_len, offset=data_at)
    columns = {_ALIASES.get(n, n): n for n in names}
    data = pd.DataFrame(
        {name: rows[n] for name, n in columns.items() if channels is None or name in channels}
    )

    info = _decode(raw[info_at : info_at + info_len].split(b"\0")[0])
    weekend = _section(info, "WeekendInfo")
    car = _player_car(info)
    tree = _section(info, "CarSetup")
    tree.pop("UpdateCount", None)
    name = re.search(r"^ *DriverSetupName: *(.*)$", info, re.MULTILINE)
    track = weekend.get("TrackDisplayName", "")
    setup = None
    if tree:
        setup = from_nested(
            tree,
            car=car,
            track=track,
            name=name[1].strip().strip('"') if name else "",
            source=Path(path).name,
        )
    density = re.search(r"^ *DriverCarFuelKgPerLtr: *([\d.]+)", info, re.MULTILINE)
    return IbtFile(
        data,
        float(rate),
        setup,
        car,
        track,
        Path(path).name,
        float(density[1]) if density else 0.75,
    )


def _decode(text: bytes) -> str:
    """Some files are written in UTF-8 and some in Windows-1252."""
    try:
        return text.decode("utf-8")
    except UnicodeDecodeError:
        return text.decode("cp1252", errors="replace")


def _section(info: str, name: str) -> dict:
    """Parses one top-level block. The whole text is often not valid YAML, because other
    drivers' names are written into it unescaped."""
    match = re.search(rf"^{name}:[^\n]*\n((?:[ \t]+[^\n]*\n?|\r?\n)*)", info, re.MULTILINE)
    if not match:
        return {}
    # BaseLoader keeps '1/16' and '0010' as the text iRacing wrote.
    return yaml.load(match[1], Loader=yaml.BaseLoader) or {}


def _player_car(info: str) -> str:
    index = re.search(r"^ *DriverCarIdx: *(\d+)", info, re.MULTILINE)
    if not index:
        return ""
    # Other blocks list the same car numbers, so take the entry that names a car.
    for entry in re.split(r"^ *- (?=CarIdx:)", info, flags=re.MULTILINE)[1:]:
        car = re.search(r"^ *CarScreenName: *(.*)$", entry, re.MULTILINE)
        if car and re.match(rf"CarIdx: *{index[1]}\s*$", entry, re.MULTILINE):
            return car[1].strip().strip('"')
    return ""
