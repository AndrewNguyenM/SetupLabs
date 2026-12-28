"""Garage setups: a flat list of settings, read from an HTML export or an .ibt file."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

# Readings the garage shows next to the settings. They change after every run, so they
# must not make the same setup look like a new one.
_READINGS = re.compile(r"last|temps|tread|tyreremain|treadremain|at speed|atspeed", re.IGNORECASE)

# Figures the garage works out from the settings, and things that don't change how the car drives.
_DERIVED = re.compile(
    r"CornerWeight|CrossWeight|FWtdist|NoseWeight|FrontDownforce|Balance$|^LD$|DownforceToDrag"
    r"|Defl$|FenderHeight|SplitterHeight|^SpeedIn|TorsionBarTurns|Light|Led|Dash|FuelLowWarning"
    r"|FuelTarget|ThrottleShape"
)
# Fuel squashes the springs, so a fuller tank lowers the ride heights the garage shows. In real
# GT3 files, 39 litres more lowered the front by 0.5 mm and the rear by 0.8 mm.
_MM_PER_LITRE = 0.03
_ROUNDING_MM = 0.15

_NUMBER = r"[-+]?\d+(?:\.\d+)?"
_FRACTION = re.compile(rf"^(?:({_NUMBER}) x )?([-+]?\d+)/(\d+)\s*(\D*)$")
_PLAIN = re.compile(rf"^({_NUMBER})\s*(.*)$")


def parse_value(text: str) -> tuple[float | None, str]:
    """Splits '600 lbs/in' into a number and a unit. Text settings give (None, '')."""
    text = text.strip()
    if match := _FRACTION.match(text):
        count, top, bottom, unit = match.groups()
        # '45/55' is a pair of diff ramp angles, not a length.
        if count is None and not unit.strip():
            return None, ""
        if int(bottom) == 0:
            return None, ""
        return float(count or 1) * int(top) / int(bottom), _unit(unit)
    if match := _PLAIN.match(text):
        return float(match[1]), _unit(match[2])
    return None, ""


def _unit(text: str) -> str:
    text = text.strip().rstrip(".")
    if text in ("°", "degrees"):  # iRacing has written the same angle in three ways
        return "deg"
    return "in" if text == '"' else text


@dataclass(frozen=True)
class Setting:
    section: str
    name: str
    text: str

    @property
    def number(self) -> float | None:
        return parse_value(self.text)[0]

    @property
    def unit(self) -> str:
        return parse_value(self.text)[1]

    @property
    def is_reading(self) -> bool:
        return bool(_READINGS.search(self.name))

    @property
    def is_derived(self) -> bool:
        return bool(_DERIVED.search(self.name))

    @property
    def value(self) -> tuple:
        """What to compare: the same for '-4.0 deg' and '-4.0°'."""
        number, unit = parse_value(self.text)
        return (self.text.strip(),) if number is None else (number, unit)


def place(s: Setting) -> tuple[str, str]:
    """A setting's name and axle ("front", "rear" or ""), from its own name or else its section."""
    if own := re.match(r"(Front|Rear)(?=[A-Z])", s.name):
        return s.name[own.end() :], own[1].lower()
    section = re.match(r"(?:Left|Right)?(Front|Rear)", s.section.split(" / ")[-1])
    return s.name, section[1].lower() if section else ""


@dataclass
class Setup:
    car: str
    name: str
    track: str
    settings: list[Setting]
    source: str = ""

    @property
    def setup_id(self) -> str:
        """Same car and same garage values give the same ID, whatever the file is called."""
        rows = sorted((s.section, s.name, s.value) for s in self.settings if not s.is_reading)
        return hashlib.sha256(repr((self.car, rows)).encode()).hexdigest()[:12]

    @property
    def fuel(self) -> float | None:
        return next((s.number for s in self.settings if s.name == "FuelLevel"), None)

    def get(self, section: str, name: str) -> Setting:
        for s in self.settings:
            if (s.section.lower(), s.name.lower()) == (section.lower(), name.lower()):
                return s
        raise KeyError(f"{section} / {name}")

    def number(self, section: str, name: str) -> float | None:
        """A value by the last part of its section, such as LeftFront, or None if absent."""
        for s in self.settings:
            if s.section.split(" / ")[-1] == section and s.name == name:
                return s.number
        return None

    def diff(self, other: Setup) -> list[tuple[str, str, str, str]]:
        """(section, setting, this value, other value) for each garage value that differs."""
        mine = {(s.section, s.name): s.text for s in self.settings if not s.is_reading}
        theirs = {(s.section, s.name): s.text for s in other.settings if not s.is_reading}
        return [
            (*key, mine.get(key, ""), theirs.get(key, ""))
            for key in sorted(mine.keys() | theirs.keys())
            if mine.get(key) != theirs.get(key)
        ]

    def changes(self, other: Setup) -> list[tuple[Setting | None, Setting | None]]:
        """The settings a driver would have had to change to get from this setup to `other`.

        Fuel is left out, and so are ride heights that differ only because of it.
        """
        mine, theirs = (
            {(s.section, s.name): s for s in x.settings if not (s.is_reading or s.is_derived)}
            for x in (self, other)
        )
        extra = (other.fuel or 0) - (self.fuel or 0) if self.fuel and other.fuel else 0
        out = []
        for key in dict.fromkeys([*mine, *theirs]):
            a, b = mine.get(key), theirs.get(key)
            if key[1] == "FuelLevel" or (a and b and a.value == b.value):
                continue
            if key[1] == "RideHeight" and a and b and _fuel_explains(a, b, extra):
                continue
            out.append((a, b))
        return out


def _fuel_explains(a: Setting, b: Setting, extra: float) -> bool:
    if a.unit != "mm" or b.unit != "mm" or a.number is None or b.number is None:
        return False
    rise = b.number - a.number
    by_fuel = -extra * _MM_PER_LITRE
    return min(by_fuel, 0) - _ROUNDING_MM <= rise <= max(by_fuel, 0) + _ROUNDING_MM


def alike(found: Iterable[Setup]) -> dict[str, str]:
    """Maps each setup's ID to the ID of the first setup that is the same apart from fuel."""
    firsts: list[Setup] = []
    out: dict[str, str] = {}
    for setup in found:
        if setup.setup_id in out:
            continue
        same = next((f for f in firsts if f.car == setup.car and not f.changes(setup)), None)
        if same is None:
            firsts.append(setup)
        out[setup.setup_id] = (same or setup).setup_id
    return out


class _GarageParser(HTMLParser):
    """The export is <H2><U>SECTION:</U></H2> then 'Name: <U>value</U><br>' pairs.

    A setting with several values repeats <U> with no new name, or with the word 'of'
    before a maximum.
    """

    def __init__(self):
        super().__init__()
        self.title = ""
        self.rows: list[Setting] = []
        self._in_h2 = self._in_u = self._seen_title = False
        self._section = self._name = self._text = self._h2 = ""
        self._count = 0

    def handle_starttag(self, tag, attrs):
        if tag == "h2":
            self._in_h2, self._h2 = True, ""
        elif tag == "u" and not self._in_h2:
            label = self._text.strip()
            if label.endswith(":"):
                self._name, self._count = label[:-1].strip(), 1
            else:
                self._count += 1
            self._maximum = label == "of"
            self._in_u, self._text = True, ""
        elif tag == "br" and self._in_h2:
            self._h2 += "\n"

    def handle_endtag(self, tag):
        if tag == "h2":
            self._in_h2, self._text = False, ""
            if not self._seen_title:
                self.title, self._seen_title = self._h2, True
            else:
                self._section = self._h2.strip().rstrip(":")
        elif tag == "u" and self._in_u:
            name = self._name
            if self._maximum:
                name += " (max)"
            elif self._count > 1:
                name += f" [{self._count}]"
            if self._section and name:
                self.rows.append(Setting(self._section, name, self._text.strip()))
            self._in_u, self._text = False, ""

    def handle_data(self, data):
        if self._in_h2:
            self._h2 += data
        else:
            self._text += data


def load_html(path: str | Path) -> Setup:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    parser = _GarageParser()
    parser.feed(text)
    car = re.search(r"(\S.*?) setup:\s*(.*)", parser.title)
    track = re.search(r"track:\s*(.*)", parser.title)
    if not car or not parser.rows:
        raise ValueError(f"{Path(path).name} is not an iRacing garage export")
    return Setup(
        car=car[1].strip(),
        name=car[2].strip().strip("<>"),
        track=track[1].strip() if track else "",
        settings=parser.rows,
        source=Path(path).name,
    )


def from_nested(tree: dict, **info) -> Setup:
    """Flattens the CarSetup block of an .ibt file. Sections are joined with ' / '."""
    rows: list[Setting] = []

    def walk(node: dict, path: tuple[str, ...]):
        for key, value in node.items():
            if isinstance(value, dict):
                walk(value, (*path, key))
            elif path:
                rows.append(Setting(" / ".join(path), key, "" if value is None else str(value)))

    walk(tree, ())
    return Setup(settings=rows, **info)
