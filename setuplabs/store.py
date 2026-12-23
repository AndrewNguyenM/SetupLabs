"""The four linked tables: setups, setup values, runs and laps, in one local SQLite file."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .lap import Lap, summarise
from .setups import Setup

_SCHEMA = """
CREATE TABLE IF NOT EXISTS setups (
    setup_id TEXT PRIMARY KEY, car TEXT, name TEXT, season TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS setup_values (
    setup_id TEXT REFERENCES setups, section TEXT, setting TEXT,
    text TEXT, number REAL, unit TEXT, is_reading INTEGER,
    PRIMARY KEY (setup_id, section, setting));
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, setup_id TEXT REFERENCES setups, car TEXT, track TEXT,
    start_fuel_l REAL, air_temp_c REAL, track_temp_c REAL,
    purpose TEXT CHECK (purpose IN ('single_lap', 'race', 'sweep', 'setup_test')), note TEXT);
CREATE TABLE IF NOT EXISTS laps (
    lap_id TEXT PRIMARY KEY, run_id TEXT REFERENCES runs, car TEXT, track TEXT,
    lap_number INTEGER, lap_time REAL NOT NULL, clean INTEGER, summary TEXT,
    setup_link TEXT NOT NULL CHECK (setup_link IN ('telemetry', 'manual', 'none')), source TEXT);
"""


class Store:
    def __init__(self, path: str | Path = "data/setuplabs.sqlite"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_SCHEMA)

    def add_setup(self, setup: Setup, season: str | None = None) -> str:
        sid = setup.setup_id
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO setups VALUES (?,?,?,?,?)",
                (sid, setup.car, setup.name, season, setup.source),
            )
            self.db.executemany(
                "INSERT OR REPLACE INTO setup_values VALUES (?,?,?,?,?,?,?)",
                [
                    (sid, s.section, s.name, s.text, s.number, s.unit, s.is_reading)
                    for s in setup.settings
                ],
            )
        return sid

    def add_run(self, run_id: str, setup_id: str | None, car: str, track: str, **info) -> str:
        keys = ("start_fuel_l", "air_temp_c", "track_temp_c", "purpose", "note")
        if unknown := info.keys() - set(keys):
            raise TypeError(f"unknown run fields: {sorted(unknown)}")
        known = self.db.execute("SELECT 1 FROM setups WHERE setup_id = ?", (setup_id,)).fetchone()
        if setup_id and not known:
            raise ValueError(f"no setup {setup_id} has been imported")
        with self.db:
            self.db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET "
                "setup_id=COALESCE(excluded.setup_id, setup_id), "
                + ", ".join(f"{k}=COALESCE(excluded.{k}, {k})" for k in keys),
                (run_id, setup_id, car, track, *(info.get(k) for k in keys)),
            )
        return run_id

    def add_lap(self, lap: Lap, setup_link: str = "none") -> str:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO laps VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    lap.lap_id,
                    lap.run_id or None,
                    lap.car,
                    lap.track,
                    lap.lap_number,
                    lap.lap_time,
                    lap.clean,
                    json.dumps(summarise(lap)),
                    setup_link,
                    lap.source,
                ),
            )
        return lap.lap_id

    def laps(self, linked_only: bool = False) -> list[dict]:
        """All laps, or only those with a known setup, which are the ones a setup model may use."""
        rows = self.db.execute(
            "SELECT laps.*, runs.setup_id FROM laps LEFT JOIN runs USING (run_id) ORDER BY laps.rowid"
        )
        out = [dict(r) | {"summary": json.loads(r["summary"])} for r in rows]
        return [r for r in out if r["setup_id"]] if linked_only else out
