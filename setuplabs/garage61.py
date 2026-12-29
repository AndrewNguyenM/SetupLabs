"""Reads Garage61 lap CSV exports."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pandas as pd

from .lap import Lap

# "Garage 61 - <driver> - <car> - <track> - <mm.ss.mmm> - <lap id>.csv". Some tools
# swap the spaces for underscores when a file is uploaded.
_NAME = re.compile(
    r"Garage 61 - (?P<driver>.+?) - (?P<rest>.+) - (?P<time>\d+\.\d{2}\.\d{3}) - (?P<id>[0-9A-Z]{26})"
)


def parse_name(path: str | Path) -> dict:
    """Car, track, lap time and lap ID. The file holds none of these inside."""
    # An underscore can also stand for a lost accent, which matters for one track.
    stem = Path(path).stem.replace("Nu_rburg", "Nürburg").replace("_", " ")
    stem = unicodedata.normalize("NFC", stem)
    match = _NAME.search(stem)
    if not match:
        raise ValueError(f"not a Garage61 lap file name: {Path(path).name}")
    car, _, track = match["rest"].partition(" - ")
    minutes, seconds, millis = match["time"].split(".")
    return {
        "driver": match["driver"],
        "car": car,
        "track": track,
        "lap_time": int(minutes) * 60 + int(seconds) + int(millis) / 1000,
        "lap_id": match["id"],
    }


def load(path: str | Path, name: str = "") -> Lap:
    """`name` is the file's real name, if it is still being copied."""
    name = name or Path(path).name
    info = parse_name(name)
    data = pd.read_csv(path)
    # The first or last row can belong to the neighbouring lap.
    pct = data["LapDistPct"].to_numpy()
    if len(pct) > 1 and pct[0] > 0.5 > pct[1]:
        data = data.iloc[1:]
    if len(pct) > 1 and pct[-1] < 0.5 < pct[-2]:
        data = data.iloc[:-1]
    data = data.reset_index(drop=True)

    rate = 60.0
    if abs(len(data) / rate - info["lap_time"]) > 0.1:
        raise ValueError(
            f"{name}: {len(data)} rows do not match a {info['lap_time']:.3f} s lap at 60 Hz"
        )
    del info["driver"]
    lap = Lap(data, rate=rate, source=name, **info)
    # Garage61 does not document codes other than 3, so any other leaves the lap undecided.
    if "PositionType" in data and lap.on_track().all():
        lap.clean = True
    return lap
