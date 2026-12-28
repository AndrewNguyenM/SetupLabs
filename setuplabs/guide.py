"""General setup advice: what to try when the car does something the driver dislikes.

This is common knowledge from published guides, not something measured from the driver's laps.
It covers settings the simulator can't judge, so every suggestion is a guess until a test
drive (see `trial`) has shown what it does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .results import tidy, words
from .setups import Setting, Setup, place

SOURCES = {
    "mclaren": (
        "iRacing's McLaren 720S GT3 manual",
        "https://s100.iracing.com/wp-content/uploads/2024/09/Mclaren-720S-GT3_V2.pdf",
    ),
    "aston": (
        "iRacing's Aston Martin GT3 manual",
        "https://s100.iracing.com/wp-content/uploads/2026/01/Aston-Martin-GT3-Evo-V1.pdf",
    ),
    "sheet": (
        "Learn Car Setup for iRacing",
        "https://learnsetup.gitbook.io/learn-car-setup-for-iracing/cheat-sheet-setup-changes-for-oversteer-and-understeer",
    ),
    "coach": (
        "Coach Dave Academy on the McLaren",
        "https://coachdaveacademy.com/tutorials/iracing-guide-the-new-mclaren-720s-gt3-evo/",
    ),
}

# Each setting: its name on screen, the names cars give it, and its axle ("" for the whole car).
_SETTINGS = {
    "front bar": ("Front anti-roll bar", ("ArbBlades", "ArbBlade", "ArbSetting"), "front"),
    "rear bar": ("Rear anti-roll bar", ("ArbBlades", "ArbBlade", "ArbSetting"), "rear"),
    "front springs": ("Front springs", ("SpringRate",), "front"),
    "rear springs": ("Rear springs", ("SpringRate",), "rear"),
    "wing": ("Rear wing", ("WingAngle",), "rear"),
    "rear height": ("Rear ride height", ("RideHeight",), "rear"),
    "rear toe": ("Rear toe-in", ("ToeIn",), "rear"),
    "bias": ("Brake bias", ("BrakePressureBias",), None),
    "preload": ("Differential preload", ("DiffPreload",), None),
    "tc": ("Traction control", ("TcSetting",), None),
    "front lsc": (
        "Front low-speed compression damping",
        ("LowSpeedCompressionDamping", "LsCompDamping"),
        "front",
    ),
    "rear lsr": (
        "Rear low-speed rebound damping",
        ("LowSpeedReboundDamping", "LsRbdDamping"),
        "rear",
    ),
    "front hsc": (
        "Front high-speed compression damping",
        ("HighSpeedCompressionDamping", "HsCompDamping"),
        "front",
    ),
    "rear hsc": (
        "Rear high-speed compression damping",
        ("HighSpeedCompressionDamping", "HsCompDamping"),
        "rear",
    ),
}

# The numbers on bars and dampers run in opposite directions on different cars, so a target is
# only shown where the car's own manual says which way they run. +1: a higher number is more.
_NUMBERS_RUN = {
    "McLaren 720S GT3 EVO": {"rear bar": 1, "damper": -1, "tc": 1},
    "Ferrari 296 GT3": {"damper": 1, "tc": 1},
}
_DAMPERS = ("front lsc", "rear lsr", "front hsc", "rear hsc")
# Settings whose numbers are physical, so more is always more: how far to move, and the unit.
_PHYSICAL = {
    "wing": (1.0, "deg"),
    "rear height": (2.0, "mm"),
    "rear toe": (0.5, "mm"),
    "bias": (1.0, "%"),
    "preload": (10.0, "Nm"),
}


@dataclass(frozen=True)
class Fix:
    setting: str
    more: bool  # stiffer, higher, further forward, or simply more
    why: str
    cost: str
    sources: tuple[str, ...]

    @property
    def id(self) -> str:
        return f"{self.setting} {'+' if self.more else '-'}"


# What each problem calls for, by place in the corner, most promising first. A change is left
# out where the sources contradict each other.
PROBLEMS = {
    "push": ("The front pushes wide", {
        "entry": ("Braking and turning in", (
            Fix("bias", False, "The front tires do less braking, so they have more grip left to turn.",
                "The rear is less stable under braking.", ("mclaren", "aston")),
            Fix("preload", False, "A looser differential lets the rear wheels turn at different speeds off the throttle.",
                "The rear can step out more when you lift.", ("mclaren", "sheet")),
            Fix("front lsc", False, "The nose drops more easily as you brake, which loads the front tires.",
                "The nose moves around more.", ("aston", "sheet")),
            Fix("front bar", False, "The two front tires share the load more evenly.",
                "The car rolls more and reacts more slowly.", ("aston", "sheet")),
        )),
        "slow": ("The middle of slow corners", (
            Fix("front bar", False, "The two front tires share the load more evenly.",
                "The car rolls more and reacts more slowly.", ("aston", "sheet")),
            Fix("rear bar", True, "It takes some grip from the rear, so the front has relatively more.",
                "Less traction out of slow corners.", ("aston", "sheet")),
            Fix("front springs", False, "The front tires follow the road better.",
                "The ride height, and so the downforce, varies more.", ("mclaren", "sheet")),
        )),
        "fast": ("The middle of fast corners", (
            Fix("wing", False, "It moves the downforce balance toward the front, and adds top speed.",
                "Less downforce in total, so the rear is lighter everywhere.", ("mclaren", "aston")),
            Fix("rear height", True, "It tips the car forward, which moves the downforce balance toward the front.",
                "The rear is less planted in fast corners.", ("mclaren", "sheet")),
            Fix("front bar", False, "The two front tires share the load more evenly.",
                "The car rolls more and reacts more slowly.", ("aston", "sheet")),
        )),
        "exit": ("Getting on the throttle", (
            Fix("preload", True, "The rear wheels turn together more, which helps push the car around on power.",
                "More understeer when you're off the throttle.", ("mclaren", "sheet")),
            Fix("rear bar", True, "It takes some grip from the rear, so the front has relatively more.",
                "Less traction out of slow corners.", ("aston", "sheet")),
        )),
    }),
    "loose": ("The rear slides", {
        "entry": ("Braking and turning in", (
            Fix("bias", True, "The rear tires do less braking, so they have more grip left to hold the car.",
                "The front tires lock sooner, and the car may push wide.", ("mclaren", "aston")),
            Fix("preload", True, "The rear wheels turn together more, which steadies the car off the throttle.",
                "More understeer into corners, and a looser rear on power.", ("mclaren", "sheet")),
            Fix("rear lsr", True, "The rear rises more slowly as you brake.",
                "Too much adds understeer.", ("aston", "sheet")),
            Fix("front lsc", True, "The nose drops more slowly as you brake.",
                "The front pushes wide more under braking.", ("aston", "sheet")),
        )),
        "slow": ("The middle of slow corners", (
            Fix("rear bar", False, "The two rear tires share the load more evenly.",
                "The front may push wide more.", ("aston", "coach")),
            Fix("rear springs", False, "The rear tires follow the road better.",
                "The ride height, and so the downforce, varies more.", ("mclaren", "coach")),
            Fix("front bar", True, "It takes some grip from the front, so the rear has relatively more.",
                "The front has less grip, so this can cost speed.", ("aston", "sheet")),
        )),
        "fast": ("The middle of fast corners", (
            Fix("wing", True, "More downforce, and more of it on the rear.",
                "Less top speed.", ("mclaren", "aston")),
            Fix("rear height", False, "It moves the downforce balance toward the rear.",
                "Less downforce in total.", ("mclaren", "sheet")),
            Fix("rear bar", False, "The two rear tires share the load more evenly.",
                "The front may push wide more.", ("aston", "coach")),
        )),
        "exit": ("Getting on the throttle", (
            Fix("rear bar", False, "The two rear tires share the load more evenly, which helps traction.",
                "The front may push wide more.", ("aston", "coach")),
            Fix("preload", False, "Less locking makes the rear calmer on power.",
                "The rear can step out more when you lift.", ("mclaren", "sheet")),
            Fix("tc", True, "It cuts wheelspin sooner.",
                "Too much slows you out of corners.", ("mclaren", "aston")),
            Fix("rear springs", False, "The rear tires follow the road better.",
                "The ride height, and so the downforce, varies more.", ("mclaren", "coach")),
        )),
    }),
    "bumps": ("Curbs and bumps upset it", {
        "": ("", (
            Fix("front hsc", False, "The front absorbs sharp hits instead of skipping over them.",
                "The nose moves more over curbs.", ("aston",)),
            Fix("rear hsc", False, "The rear absorbs sharp hits instead of skipping over them.",
                "The rear moves more over curbs.", ("aston",)),
            Fix("rear springs", False, "The rear tires stay on the road better.",
                "The ride height, and so the downforce, varies more.", ("mclaren", "aston")),
        )),
    }),
    "straight": ("It's slow on the straights", {
        "": ("", (
            Fix("wing", False, "Less drag.",
                "Less grip in medium and fast corners, mostly at the rear.", ("mclaren", "aston")),
            Fix("rear toe", False, "The rear tires drag less.",
                "The car is less stable in a straight line.", ("mclaren", "aston")),
        )),
    }),
}  # fmt: skip

_FIXES = {
    fix.id: fix for _, places in PROBLEMS.values() for _, fixes in places.values() for fix in fixes
}


def find(setup: Setup, setting: str) -> Setting | None:
    """The car's own entry for a setting, or None if it can't be changed on this car."""
    _, names, axle = _SETTINGS[setting]
    for s in setup.settings:
        name, side = place(s)
        if s.is_reading or s.is_derived or name not in names or not s.text.strip():
            continue
        if axle is None or side == axle:
            return s
    return None


def fix(setup: Setup, fix_id: str, chosen: Fix | None = None) -> dict:
    """One suggestion for this car, ready to show. The same change can have a different reason
    in another corner, so pass `chosen` to get that reason."""
    chosen = chosen or _FIXES.get(fix_id)
    now = find(setup, chosen.setting) if chosen else None
    if now is None:
        raise ValueError("This car doesn't have that setting.")
    kind = "damper" if chosen.setting in _DAMPERS else chosen.setting
    step, unit = _PHYSICAL.get(kind, (2.0 if kind == "damper" else 1.0, None))
    runs = 1 if unit else _NUMBERS_RUN.get(setup.car, {}).get(kind)
    target = None
    if runs and now.number is not None and unit in (None, now.unit):
        number = now.number + step * runs * (1 if chosen.more else -1)
        if number >= 0 or now.number < 0:
            digits = len(now.text.split()[0].rstrip("%°").partition(".")[2])
            target = now.text.replace(now.text.split()[0].rstrip("%°"), f"{number:.{digits}f}", 1)
    return {
        "id": chosen.id,
        "setting": _SETTINGS[chosen.setting][0],
        "do": _in_words(chosen, kind),
        "now": tidy(now.text),
        "target": target and tidy(target),
        "why": chosen.why,
        "cost": chosen.cost,
        "warning": _warning(setup, chosen),
        "sources": [dict(zip(("name", "url"), SOURCES[s], strict=True)) for s in chosen.sources],
    }


def _in_words(chosen: Fix, kind: str) -> str:
    more = chosen.more
    return {
        "wing": f"About 1° {'more' if more else 'less'}",
        "rear height": f"About 2 mm {'higher' if more else 'lower'}",
        "rear toe": f"About 0.5 mm {'more' if more else 'less'}",
        "bias": f"About 1% further {'forward' if more else 'back'}",
        "preload": f"About 10 Nm {'more' if more else 'less'}",
        "tc": f"One step {'more' if more else 'less'} help",
        "damper": f"Two clicks {'more' if more else 'less'} damping",
    }.get(kind, f"One step {'stiffer' if more else 'softer'}")


def _warning(setup: Setup, chosen: Fix) -> str:
    if "springs" in chosen.setting:
        return "Set the ride heights back to where they were afterward, or you test two changes."
    splitter = next((s for s in setup.settings if "SplitterHeight" in s.name), None)
    low = splitter and splitter.unit == "mm" and splitter.number and splitter.number < 52
    if chosen.id == "rear height +" and low:
        # The limit is from the Aston Martin's manual. Other GT3 setups sit just above it.
        return (
            f"This can lower the splitter, which is at {splitter.text}. One of iRacing's GT3 "
            "manuals gives 50 mm as the least that passes inspection."
        )
    return ""


def advice(setup: Setup) -> list[dict]:
    """Every problem, with the suggestions this car has a setting for."""
    out = []
    for problem, (label, places) in PROBLEMS.items():
        found = [
            {
                "id": where,
                "label": name,
                "fixes": [fix(setup, f.id, f) for f in fixes if find(setup, f.setting)],
            }
            for where, (name, fixes) in places.items()
        ]
        out.append({"id": problem, "label": label, "places": found})
    return out


def made(before: Setup, after: Setup, fix_id: str) -> bool | None:
    """Whether `after` is `before` with only this change made. None means it's made with others,
    False that it isn't made at all."""
    chosen = _FIXES[fix_id]
    a, b = find(before, chosen.setting), find(after, chosen.setting)
    if a is None or b is None or a.value == b.value:
        return False
    kind = "damper" if chosen.setting in _DAMPERS else chosen.setting
    runs = 1 if kind in _PHYSICAL or "springs" in kind else None
    runs = runs or _NUMBERS_RUN.get(before.car, {}).get(kind)
    known = runs and None not in (a.number, b.number)
    if known and ((b.number - a.number) * runs > 0) != chosen.more:
        return False
    allowed = {place(a)}
    if "springs" in chosen.setting or chosen.setting == "rear height":
        # Neither can move alone: the other heights and the rubber gaps shift a little with them.
        allowed |= {
            (n, side) for n in ("RideHeight", "BumpRubberGap") for side in ("front", "rear")
        }
    others = {place(x or y) for x, y in before.changes(after)} - allowed
    return None if others else True


def name_of(s: Setting) -> str:
    name, side = place(s)
    text = words(name)
    return f"{side.capitalize()} {text[:1].lower()}{text[1:]}" if side else text


def compare(mine: Setup, theirs: Setup) -> dict:
    """What another setup for the same car does differently, setting by setting.

    A garage export spells the names its own way ("LEFT FRONT", "Spring rate") and may use
    other units. Values in other units are counted, not compared.
    """

    def key(s: Setting) -> tuple[str, str]:
        plain = (re.sub(r"[^a-z0-9]", "", x.lower()) for x in (s.section.split(" / ")[-1], s.name))
        return tuple(plain)

    def adjustable(setup: Setup) -> dict:
        return {
            key(s): s
            for s in setup.settings
            if not (s.is_reading or s.is_derived or place(s)[0] == "FuelLevel")
        }

    ours, other = adjustable(mine), adjustable(theirs)
    shared = ours.keys() & other.keys()
    if len(shared) < 0.6 * len(ours):
        raise ValueError("That setup looks like it's for a different car.")
    rows, units = {}, 0
    for k in (k for k in ours if k in shared):
        a, b = ours[k], other[k]
        if a.value == b.value:
            continue
        if a.unit != b.unit:
            units += 1
            continue
        rows.setdefault(name_of(a), (tidy(a.text), tidy(b.text)))  # left and right match
    return {
        "rows": [[name, *values] for name, values in rows.items()],
        "otherUnits": units,
        "missing": len(ours) - len(shared),
    }
