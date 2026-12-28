"""A test drive of one setup change: your setup, the change, then your setup again.

Driving your own setup on both sides of the change is what separates the change from you
getting quicker, or the track getting hotter, during the session.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import guide
from .noise import compare_runs
from .setups import Setup

GOAL = {"before": 4, "change": 8, "after": 4}  # usable laps


@dataclass(frozen=True)
class Run:
    when: str
    setup: Setup
    times: list[float]  # usable laps


def judge(baseline: Setup, fix_id: str, runs: list[Run]) -> dict:
    """Sorts the runs, in the order driven, into the three parts and compares them."""
    kinds = [_kind(baseline, fix_id, run) for run in runs]
    changed = [i for i, (kind, _) in enumerate(kinds) if kind == "change"]
    parts = []
    for i, (kind, note) in enumerate(kinds):
        if kind == "baseline":
            kind = "after" if changed and i > changed[-1] else "before"
            if changed and changed[0] < i < changed[-1]:
                kind = "between"
        parts.append((kind, note))
    laps = {
        part: sum(
            len(run.times) for run, (kind, _) in zip(runs, parts, strict=True) if kind == part
        )
        for part in GOAL
    }
    out = {
        "goal": GOAL,
        "laps": laps,
        "complete": all(laps[part] >= GOAL[part] for part in GOAL),
        "runs": [
            {"when": run.when, "laps": len(run.times), "part": kind, "note": note}
            for run, (kind, note) in zip(runs, parts, strict=True)
        ],
        "verdict": None,
    }
    used = [
        ("change" if kind == "change" else "baseline", run.times)
        for run, (kind, _) in zip(runs, parts, strict=True)
        if kind != "other" and run.times
    ]
    try:
        found = compare_runs(used)
    except ValueError:  # too few laps so far, or a part is missing
        return out
    out["verdict"] = {
        "says": found.verdict,
        "gain": found.gain,
        "low": found.low,
        "high": found.high,
    }
    return out


def _kind(baseline: Setup, fix_id: str, run: Run) -> tuple[str, str]:
    others = baseline.changes(run.setup)
    if not others:
        return "baseline", ""
    if guide.made(baseline, run.setup, fix_id):
        return "change", ""
    names = list(dict.fromkeys(guide.name_of(a or b) for a, b in others))
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return "other", f"{', '.join(names[:3])}{more} changed"
