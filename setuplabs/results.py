"""Turns a study into plain numbers and text that the app's screens can draw."""

from __future__ import annotations

import re
from datetime import date

import numpy as np

from .coach import AIMS, Pass, coach
from .corners import LapLoss, find_losses, time_at
from .grip import REACHES_LIMIT, hard_stops
from .lap import Lap, lap_position
from .lapsim import Change
from .noise import race_score
from .optimize import MAX_UNSEEN_ERROR, MIN_SPREAD_MM, Advice
from .report import IDEAS, Study
from .setups import Setup, place

METRES_PER_POINT = 7.5
ZONE_GAP_M = 60  # stops that start closer together than this belong to the same corner
ZONE_POINTS = 120
MAP_WIDTH = 1000
MAP_MARGIN = 50


def payload(study: Study, setup: Setup | None = None) -> dict:
    laps = sorted(study.laps, key=lambda lap: (recorded(lap.run_id), lap.lap_number or 0))
    best = next(i for i, lap in enumerate(laps) if lap is study.best)
    length = float(study.best.distance()[-1])
    points = int(np.clip(length / METRES_PER_POINT, 400, 3000))
    traces = [_trace(lap, points) for lap in laps]
    runs = list(dict.fromkeys(lap.run_id for lap in laps))
    track_map = _map(study.best, points)
    losses = find_losses(laps)
    for lap, trace in zip(laps, traces, strict=True):
        trace |= {"run": runs.index(lap.run_id), "number": lap.lap_number, "time": lap.lap_time}
    zones, elsewhere = _zones(laps, length)
    for zone in zones:
        zone["pin"] = _pin(track_map, zone["at"]) if track_map else None
    return {
        "car": study.car,
        "track": study.track,
        "setup": _setup_name(setup),
        "length": round(length),
        "best": best,
        "runs": [run_label(run) for run in runs],
        "laps": traces,
        "otherSetupLaps": study.other_setup_laps,
        "map": track_map,
        "zones": zones,
        "stops": _stops(laps, elsewhere),
        "brakes": _brakes(study, setup),
        "losses": _losses(losses, length) if losses else None,
        "driving": _driving(laps, losses) if losses else None,
        "race": _race(study),
        "noise": study.noise.sd if study.noise else None,
        "ideas": [_idea(name, advice) for name, advice in study.ideas.items()],
        "sessions": [
            {"name": f"{s.track}, {run_label(s.run_id)}", "track": s.track, "error": s.error}
            for s in study.sessions
        ],
        "maxError": MAX_UNSEEN_ERROR,
        "spread": study.spread_mm,
        "needSpread": MIN_SPREAD_MM,
        "problem": study.problem,
        "garage": garage(setup, study.ideas) if setup else None,
    }


def recorded(name: str) -> str:
    """The date and time iRacing writes into a file name, or the name itself if it has none."""
    found = re.search(r"\d{4}-\d\d-\d\d \d\d-\d\d-\d\d", name)
    return found[0] if found else name


def run_label(name: str) -> str:
    day, _, time = recorded(name).partition(" ")
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return name
    return f"{when:%b} {when.day}, {time[:2]}:{time[3:5]}"


def _setup_name(setup: Setup | None) -> str:
    return re.split(r"[\\/]", setup.name)[-1] if setup else ""


def _trace(lap: Lap, points: int) -> dict:
    """The lap at evenly spaced positions, so that any two laps can be compared."""
    where = lap_position(lap)
    grid = np.arange(points) / points

    def at(values, digits):
        return np.interp(grid, where, values).round(digits).tolist()

    return {
        "clock": time_at(lap, grid).round(3).tolist(),
        "speed": at(lap.channel("Speed") * 3.6, 1),
        "brake": at(lap.channel("Brake") * 100, 0),
        "throttle": at(lap.channel("Throttle") * 100, 0),
    }


def _map(lap: Lap, points: int) -> dict | None:
    """The track outline, turned so that its longest side lies flat."""
    if not {"Lat", "Lon"} <= set(lap.data):
        return None
    where, grid = lap_position(lap), np.arange(points) / points
    lat, lon = (np.interp(grid, where, lap.channel(name)) for name in ("Lat", "Lon"))
    if np.ptp(lat) == 0 or np.ptp(lon) == 0:
        return None
    xy = np.column_stack([(lon - lon.mean()) * np.cos(np.radians(lat.mean())), lat.mean() - lat])
    turn = np.linalg.svd(xy, full_matrices=False)[2]
    if np.linalg.det(turn) < 0:  # a reflection would draw the track mirrored
        turn[1] *= -1
    xy = xy @ turn.T
    xy = (xy - xy.min(axis=0)) * (MAP_WIDTH - 2 * MAP_MARGIN) / np.ptp(xy[:, 0]) + MAP_MARGIN
    return {"points": xy.round(1).tolist(), "height": round(float(xy[:, 1].max()) + MAP_MARGIN)}


def _pin(track_map: dict, at: float) -> list[float]:
    """Where to put a number: beside the track, on the side with more room."""
    xy = np.array(track_map["points"])
    i = int(at * len(xy)) % len(xy)
    along = xy[(i + 4) % len(xy)] - xy[i - 4]
    side = np.array([-along[1], along[0]]) / max(np.hypot(*along), 1e-9) * 46
    choices = [xy[i] + side, xy[i] - side]
    return max(choices, key=lambda p: np.hypot(*(xy - p).T).min()).round(1).tolist()


def _zones(laps: list[Lap], length: float) -> tuple[list[dict], int]:
    """Groups hard stops by where they start. Also counts the stops that fit no group."""
    found = []
    for i, lap in enumerate(laps):
        where = lap_position(lap)
        found += [(float(where[s.start]), float(where[s.end - 1]), i, s) for s in hard_stops(lap)]
    if not found:
        return [], 0
    found.sort(key=lambda stop: stop[0])
    breaks = np.flatnonzero(np.diff([stop[0] for stop in found]) * length > ZONE_GAP_M) + 1
    groups = [found[a:b] for a, b in zip([0, *breaks], [*breaks, len(found)], strict=True)]
    # A stop that few laps contain is a mistake or a lift, not a braking zone.
    enough = max(len(laps) / 4, min(len(laps), 2))
    zones = [g for g in groups if len({stop[2] for stop in g}) >= enough]
    return [_zone(g, laps, length) for g in zones], len(found) - sum(map(len, zones))


def _zone(group: list[tuple], laps: list[Lap], length: float) -> dict:
    margin = 40 / length
    at = float(np.median([stop[0] for stop in group]))
    start = max(min(np.quantile([stop[0] for stop in group], 0.1), at) - margin, 0)
    end = min(np.quantile([stop[1] for stop in group], 0.9) + margin, 1)
    edges = np.linspace(start, end, ZONE_POINTS + 1)
    pedals, abs_on = [], []
    for lap in laps:
        where = lap_position(lap)
        pedals.append(np.interp(edges[:-1], where, lap.channel("Brake") * 100).round().tolist())
        active = np.zeros(len(where))
        if "ABSActive" in lap.data:
            active = lap.data["ABSActive"].to_numpy(float)
        # Marks a point if the ABS worked anywhere up to the next one, so short bursts survive.
        before = np.concatenate([[0], np.cumsum(active)])
        count = np.diff(before[np.searchsorted(where, edges)])
        abs_on.append(((count > 0) | (np.interp(edges[:-1], where, active) >= 0.5)).tolist())
    stops = [stop[3] for stop in group]
    return {
        "at": at,
        "metres": round(at * length),
        "from": float(start * length),
        "to": float(end * length),
        "span": [float(at), float(np.median([stop[1] for stop in group]))],
        "count": len(stops),
        "hits": sum(stop.abs_before_turn for stop in stops),
        "entry": round(float(np.mean([stop.entry_speed for stop in stops])) * 3.6),
        "peak": round(float(np.median([stop.peak_pedal for stop in stops])) * 100),
        "pedal": pedals,
        "abs": abs_on,
    }


def _stops(laps: list[Lap], elsewhere: int) -> dict:
    stops = [stop for lap in laps for stop in hard_stops(lap)]
    return {
        "count": len(stops),
        "hits": sum(stop.abs_before_turn for stop in stops),
        "elsewhere": elsewhere,
        "absEver": _abs_ever(laps),
    }


def _losses(found: LapLoss, length: float) -> dict:
    return {
        "ideal": found.ideal,
        "corners": [
            {
                "from": c.start,
                "to": c.end,
                "metres": round(c.slowest * length),
                "typical": c.typical,
                "quickest": c.quickest,
                "laps": [
                    {"loss": round(loss, 3), "slowest": round(v * 3.6), "wide": wide}
                    for loss, v, wide in zip(c.losses, c.speeds, c.wide, strict=True)
                ],
            }
            for c in found.corners
        ],
    }


def _driving(laps: list[Lap], losses: LapLoss) -> dict | None:
    """Coaching for each corner, in the same order as the losses."""
    found = coach(laps, losses)
    if found is None:
        return None
    length = float(laps[0].distance()[-1])  # the coach measures along this lap

    def points(one: Pass) -> dict[str, float]:
        """As shares of the lap, which the map and the traces are drawn by."""
        return {name: at / length for name, at in one.points.items()}

    return {
        "limitSeen": found.limit_seen,
        "comparable": found.comparable,
        "corners": [
            {
                "phases": c.phases,
                "usualLap": c.usual_lap,
                "aims": {name: c.aim(name) for name in AIMS},
                "advice": [vars(a) for a in c.advice],
                "braking": c.braking and vars(c.braking) | {"grade": c.braking.grade},
                "points": [points(one) for one in c.passes],
            }
            for c in found.corners
        ],
    }


def _abs_ever(laps: list[Lap]) -> bool:
    return any("ABSActive" in lap.data and bool(lap.data["ABSActive"].any()) for lap in laps)


def _brakes(study: Study, setup: Setup | None) -> dict | None:
    brakes = study.brakes
    if brakes is None:
        return None
    finding = brakes.finding
    spare = brakes.stops_on_abs < REACHES_LIMIT and "may be grip to spare" in finding
    leave_out = []
    if setup and not any(s.name == "FrontMasterCyl" for s in setup.settings):
        leave_out.append("master cylinder")
    if not _abs_ever(study.laps):
        leave_out += ["The ABS works in", "until the ABS works"]
    for words in leave_out:
        said = re.split(r"(?<=\.) ", finding)
        finding = " ".join(part for part in said if words not in part)
    if not any(hard_stops(lap) for lap in study.laps):
        finding, spare = "You never brake from above 160 km/h, so it can't judge the brakes.", False
    return {
        "finding": finding.replace("tyre", "tire"),  # the app is in American English
        "pedalAtAbs": brakes.pedal_at_abs,
        "timeToFind": spare,
    }


def _race(study: Study) -> dict | None:
    """Average pace of the best run that was long enough to have one."""
    runs = [[lap.lap_time for lap in laps] for laps in study.runs.values() if len(laps) >= 3]
    if not runs:
        return None
    score, laps = min(((race_score(run), len(run)) for run in runs), key=lambda r: r[0]["mean"])
    return {"mean": score["mean"], "dropOff": score["drop_off_per_lap"], "laps": laps}


def _idea(name: str, advice: Advice) -> dict:
    return {
        "name": name,
        "change": describe(advice.change),
        "gain": advice.gain,
        "gainLow": advice.gain_low,
        "testIt": advice.test_it,
        "checks": [
            {"name": c.name, "passed": c.passed, "note": c.note, "reasons": list(c.reasons)}
            for c in advice.checks
        ],
    }


def describe(change: Change) -> str:
    """A change in words, such as 'front 5 mm lower, rear 4 mm higher'."""
    parts = []
    for axle in ("front", "rear"):
        if mm := round(getattr(change, f"{axle}_height"), 1):
            parts.append(f"{axle} {abs(mm):g} mm {'higher' if mm > 0 else 'lower'}")
    for axle in ("front", "rear"):
        if percent := round(getattr(change, f"{axle}_spring") * 100):
            parts.append(f"{axle} springs {abs(percent)}% {'stiffer' if percent > 0 else 'softer'}")
    if percent := round(change.brake_force * 100):
        size = "smaller" if percent > 0 else "larger"
        parts.append(
            f"{abs(percent)}% {'more' if percent > 0 else 'less'} brake force "
            f"from {size} master cylinders"
        )
    return ", ".join(parts)


_WORDS = {
    "Arb": "anti-roll bar", "Ls": "low-speed", "Hs": "high-speed", "Low Speed": "low-speed",
    "High Speed": "high-speed", "Comp": "compression", "Rbd": "rebound", "Cyl": "cylinder",
    "Diff": "differential", "Damp": "damping", "Tc": "traction control",
}  # fmt: skip


def garage(setup: Setup, judged: dict) -> dict:
    """The garage sheet as rows of name, front and rear, split by what the tool can judge."""
    can = {IDEAS[name][1].removeprefix("Front") for name in judged}
    rows: dict[str, dict[str, list[str]]] = {}
    for s in setup.settings:
        if s.is_reading or s.is_derived:
            continue
        name, side = place(s)
        value = tidy(s.text)
        values = rows.setdefault(name, {}).setdefault(side, [])
        if value and value not in values:  # left and right are usually the same
            values.append(value)
    out = {"judged": [], "axles": [], "car": []}
    for name, sides in rows.items():
        text = {side: " / ".join(values) for side, values in sides.items()}
        if not any(text.values()):
            continue
        if "" in text:
            out["car"].append([words(name), text[""]])
        else:
            group = "judged" if name in can else "axles"
            out[group].append([words(name), text.get("front", ""), text.get("rear", "")])
    return out


def words(name: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    for short, full in _WORDS.items():
        text = re.sub(rf"\b{short}\b", full, text)
    text = " ".join(w if w.isupper() else w.lower() for w in text.split())
    text = re.sub(r"\babs\b", "ABS", text)
    return text[:1].upper() + text[1:]


def tidy(text: str) -> str:
    text = re.sub(r"\s*\((?:ABS|TC\d?|PED|MAP)\)$", "", text.strip())
    text = re.sub(r"\s*(?:degrees|deg|°)$", "°", text)
    return re.sub(r"^-(?=\d)", "−", text)
