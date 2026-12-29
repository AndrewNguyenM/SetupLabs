"""Compares a driver's laps with one lap from someone else, section by section.

The lap comes from a Garage61 file, which says nothing about the setup, fuel or weather. So this
shows where the other lap is quicker and what its driver does there, not why.
"""

from __future__ import annotations

import re
import unicodedata

import numpy as np

from .coach import passes_of
from .lap import Lap

SAME_LENGTH = 0.015  # how much two laps of one layout may differ in distance driven
# Words in so many track names that sharing one says nothing.
COMMON = {
    "autodromo", "circuit", "circuito", "club", "course", "de", "del", "des", "di", "du", "e",
    "full", "gp", "grand", "internacional", "international", "internazionale", "motor",
    "motorsport", "motorsports", "nazionale", "no", "park", "pits", "prix", "raceway", "racing",
    "road", "speedway", "the",
}  # fmt: skip


def same_track(lap: Lap, track: str, length: float) -> bool:
    """Garage61 and iRacing word track names differently, so the lap's length has to agree too."""
    return bool(_words(lap.track) & _words(track)) and (
        abs(float(lap.distance()[-1]) / length - 1) <= SAME_LENGTH
    )


def _words(name: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return set(re.findall(r"[a-z0-9]+", plain)) - COMMON


def compare(result: dict, lap: Lap, trace: dict) -> dict:
    """`result` is a finished analysis, and `trace` is the other lap drawn like the laps in it."""
    if not result["driving"]:
        raise ValueError("There are too few of your own laps here to compare with.")
    laps, corners, length = result["laps"], result["losses"]["corners"], result["length"]
    size = len(trace["clock"])
    edges = [corners[0]["from"], *(c["to"] for c in corners)]
    mine = np.array([_splits(one, one["time"], edges) for one in laps])
    theirs = _splits(trace, lap.lap_time, edges)
    typical = np.median(mine, axis=0)
    rows = []
    their_passes = passes_of(lap, [(c["from"], c["to"]) for c in corners], length)
    for i, (corner, coached, one) in enumerate(
        zip(corners, result["driving"]["corners"], their_passes, strict=True)
    ):
        clean = [n for n, at in enumerate(corner["laps"]) if not at["wide"]] or range(len(laps))
        a, b = int(corner["from"] * size), int(np.ceil(corner["to"] * size))
        points = [coached["points"][n] for n in clean]
        speeds = [_speeds(laps[n], a, b) for n in clean]
        rows.append(
            {
                "gap": float(typical[i] - theirs[i]),  # positive where the other lap is quicker
                "usualLap": int(min(clean, key=lambda n: abs(mine[n, i] - typical[i]))),
                "mine": {
                    **dict(zip(("arrive", "slowest"), np.median(speeds, axis=0), strict=True)),
                    "brake": _usual(points, "brake", length),
                    "full": _usual(points, "full", length),
                },
                "theirs": {
                    **dict(zip(("arrive", "slowest"), _speeds(trace, a, b), strict=True)),
                    "brake": one.points.get("brake"),
                    "full": one.points.get("full"),
                },
            }
        )
    return {
        "time": lap.lap_time,
        "gap": float((typical - theirs).sum()),
        "corners": rows,
        "trace": trace,
    }


def _splits(trace: dict, end: float, edges: list[float]) -> np.ndarray:
    grid = np.arange(len(trace["clock"]) + 1) / len(trace["clock"])
    return np.diff(np.interp(edges, grid, [*trace["clock"], end]))


def _speeds(trace: dict, a: int, b: int) -> tuple[float, float]:
    """The highest speed on the way in, and the lowest speed."""
    part = trace["speed"][a:b]
    low = int(np.argmin(part))
    return max(part[: low + 1]), part[low]


def _usual(points: list[dict], name: str, length: float) -> float | None:
    """The typical place in metres, if the driver does this on most passes."""
    found = [p[name] * length for p in points if name in p]
    return float(np.median(found)) if len(found) > len(points) / 2 else None
