"""The app's view of a folder of telemetry: what is in it, and results that are ready."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import garage61, guide, ibt, noise, reference, results, setups, trial
from .lap import BASIC_CHANNELS, Lap, usable
from .report import study

SCAN_FORMAT = 2  # raise this when what is kept about each file changes
FORMAT = 5  # raise this when a stored result would no longer fit the app
MAX_FILES = 20  # telemetry files one analysis reads. More add minutes and little accuracy
QUIET_S = 20  # a file touched more recently than this may still be recording
MAX_SHEET = 1 << 20
MAX_LAP = 64 << 20
MAX_KEPT_LAPS = 40  # laps to compare with that stay in memory
READ_ERRORS = (ValueError, KeyError, OSError, IndexError, TypeError, ArithmeticError)


def telemetry_folder() -> Path:
    """Where iRacing saves telemetry. Windows may have moved Documents, often to OneDrive."""
    homes = [Path.home() / "Documents", Path.home() / "OneDrive" / "Documents"]
    if sys.platform == "win32":
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as folders:
                value = winreg.QueryValueEx(folders, "Personal")[0]
            homes.insert(0, Path(os.path.expandvars(value)))
        except OSError:
            pass
    choices = [home / "iRacing" / "telemetry" for home in homes]
    return next((folder for folder in choices if folder.is_dir()), choices[0])


@dataclass
class Job:
    state: str = "waiting"  # waiting, working, ready or failed
    step: str = ""
    error: str = ""


def run_here(work, *args, **steps):
    return work(*args, **steps)


class Library:
    """Reads files on one background thread and analyses them on another.

    Everything it keeps goes in `home`, on this computer: added files, a summary of each
    file and finished results. Nothing is ever written to the telemetry folder.

    `read` and `study` call the function they are given. A server passes ones that do so in
    another process, because there the files come from strangers.
    """

    def __init__(
        self, folder: Path, home: Path, quiet: float = QUIET_S, read=run_here, study=run_here
    ):
        self.folder, self.home, self.quiet = folder, home, quiet
        self._run_read, self._run_study = read, study
        self.added = home / "added"
        self.finished = home / "results"
        self.sheets = home / "setups"  # garage exports
        self.others = home / "laps"  # Garage61 laps to compare with
        for path in (self.added, self.finished, self.sheets, self.others):
            path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        kept = _read_json(home / "files.json", {})
        self._scans: dict[str, dict] = kept["scans"] if kept.get("format") == SCAN_FORMAT else {}
        self._read: dict[str, Lap] = {}
        self._trials: list[dict] = _read_json(home / "tests.json", [])
        self._jobs: dict[str, Job] = {}
        self._queue: list[tuple[str, str, str, list]] = []
        self._wake = threading.Condition(self._lock)
        self._scanning = False
        self._worker: threading.Thread | None = None

    # Files

    def _paths(self) -> dict[str, tuple[Path, str]]:
        """Each file's path and a fingerprint that changes when its content does, newest first."""
        found = {}
        for folder in (self.added, self.folder):
            if not folder.is_dir():
                continue
            for path in folder.rglob("*"):
                if path.suffix.lower() != ".ibt":
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if folder == self.folder and time.time() - stat.st_mtime < self.quiet:
                    continue
                found[path.name] = (stat.st_mtime, path, _mark(path.name, stat))
        ordered = sorted(found.items(), key=lambda item: item[1][0], reverse=True)
        return {name: (path, mark) for name, (_, path, mark) in ordered}

    def files(self) -> dict:
        """What is known about every file. Starts reading any that are new."""
        paths = self._paths()
        added = {name for name, (path, _) in paths.items() if path.parent == self.added}
        with self._lock:
            known = [self._scans[mark] for _, mark in paths.values() if mark in self._scans]
            waiting = len(paths) - len(known)
            if waiting and not self._scanning:
                self._scanning = True
                threading.Thread(target=self._scan, daemon=True).start()
        known.sort(key=lambda scan: scan["recorded"], reverse=True)
        return {
            "folder": str(self.folder),
            "folderFound": self.folder.is_dir(),
            "files": [
                {k: v for k, v in s.items() if k not in ("garage", "times")}
                | {"added": s["name"] in added}
                for s in known
            ],
            "sheets": sorted(path.name for path in self.sheets.iterdir()),
            "others": sorted(path.name for path in self.others.iterdir()),
            "waiting": waiting,
        }

    def _scan(self) -> None:
        try:
            while True:
                paths = self._paths()
                with self._lock:
                    new = [(p, mark) for p, mark in paths.values() if mark not in self._scans]
                    if not new:
                        kept = {mark for _, mark in paths.values()}
                        self._scans = {m: s for m, s in self._scans.items() if m in kept}
                        self._keep_scans()
                        return
                path, mark = new[0]
                found = self._scan_one(path)
                with self._lock:
                    self._scans[mark] = found
        finally:
            with self._lock:
                self._scanning = False

    def _keep_scans(self) -> None:
        _write_json(self.home / "files.json", {"format": SCAN_FORMAT, "scans": self._scans})

    def _scan_one(self, path: Path, name: str = "") -> dict:
        try:
            return self._run_read(scan, path, name or path.name)
        except ValueError as error:  # the reader itself had to be stopped
            return _unread(name or path.name) | {"error": str(error)}

    def add(self, name: str, source, size: int) -> dict:
        """Copies in one file from the app's file picker, and rejects it if it can't be read."""
        name = re.sub(r"[^\w .()\-]", "_", re.split(r"[\\/]", name)[-1]).strip(" .")
        if name.lower().endswith((".htm", ".html")):
            return self._add_sheet(name, source, size)
        if name.lower().endswith(".csv"):
            return self._add_lap(name, source, size)
        if name.lower().endswith(".sto"):
            raise ValueError(
                "iRacing encrypts .sto files. Open the setup in iRacing's garage, export it, and "
                "add the .htm file instead."
            )
        if not name.lower().endswith(".ibt"):
            raise ValueError(
                "Only .ibt telemetry, .htm garage exports and Garage 61 .csv laps can be added."
            )
        part = self.added / f"{name}.{threading.get_ident()}.part"
        try:
            with part.open("wb") as out:
                while size > 0 and (block := source.read(min(size, 1 << 20))):
                    out.write(block)
                    size -= len(block)
            if size:
                raise ValueError("The file did not arrive whole. Try adding it again.")
            found = self._scan_one(part, name)
            if found["error"]:
                raise ValueError(found["error"])
            with self._lock:
                self._scans[_mark(name, part.stat())] = found  # so it isn't read twice
                part.replace(self.added / name)
                self._keep_scans()
        finally:
            part.unlink(missing_ok=True)
        return found

    def remove(self, name: str) -> None:
        """Deletes an added file, and every result it may have been part of."""
        for folder in (self.sheets, self.others):
            if name in {path.name for path in folder.iterdir()}:
                (folder / name).unlink()
                return
        if name not in {path.name for path in self.added.iterdir()}:
            raise ValueError("That file is no longer there.")
        path = self.added / name
        with self._lock:
            known = self._scans.pop(_mark(name, path.stat()), None)
            path.unlink()
            self._keep_scans()
        if known:
            self._forget_results(known["car"])

    def _forget_results(self, car: str, track: str | None = None) -> None:
        for path in self.finished.glob(f"{_slot(car, track)}*.json"):
            path.unlink(missing_ok=True)

    def _add_sheet(self, name: str, source, size: int) -> dict:
        if size > MAX_SHEET:
            raise ValueError("This is too large to be a garage export.")
        part = self.home / f"{threading.get_ident()}.part"
        try:
            part.write_bytes(source.read(size))
            try:
                setups.load_html(part)
            except ValueError:
                raise ValueError("This is not an iRacing garage export.") from None
            part.replace(self.sheets / name)
        finally:
            part.unlink(missing_ok=True)
        return {"name": name, "sheet": True, "usable": 0}

    def _add_lap(self, name: str, source, size: int) -> dict:
        if size > MAX_LAP:
            raise ValueError("This is too large to be one lap.")
        part = self.home / f"{threading.get_ident()}.part"
        try:
            part.write_bytes(source.read(size))
            try:
                lap = garage61.load(part, name)
            except READ_ERRORS:
                raise ValueError(
                    "This is not a lap from Garage 61, or it has been renamed. The car, track and "
                    "lap time are only in the file's name, so keep the name it came with."
                ) from None
            if lap.data[list(BASIC_CHANNELS)].isna().any(axis=None):
                raise ValueError("This lap has gaps in it.")
            part.replace(self.others / name)
        finally:
            part.unlink(missing_ok=True)
        return {"name": name, "lap": True, "usable": 0}

    # Laps from other drivers

    def _others(self, car: str, track: str, length: float) -> dict[str, Lap]:
        """The added laps of this car at this track, quickest first."""
        found = {}
        for path in self.others.iterdir():
            mark = f"{path.name}|{path.stat().st_mtime_ns}"
            if mark not in self._read:
                if len(self._read) >= MAX_KEPT_LAPS:
                    self._read.clear()
                self._read[mark] = garage61.load(path)
            lap = self._read[mark]
            if lap.car == car and reference.same_track(lap, track, length):
                found[path.name] = lap
        return dict(sorted(found.items(), key=lambda item: item[1].lap_time))

    def _finished(self, car: str, track: str) -> dict:
        found = self.result(car, track)
        if found["state"] != "ready":
            raise ValueError("Analyze your own laps here first.")
        return found["result"]

    def references(self, car: str, track: str) -> list[dict]:
        """The laps there are to compare with."""
        laps = self._others(car, track, self._finished(car, track)["length"])
        return [
            {"name": name, "driver": garage61.parse_name(name)["driver"], "time": lap.lap_time}
            for name, lap in laps.items()
        ]

    def reference(self, car: str, track: str, name: str) -> dict:
        """Where one of those laps is quicker than this driver's usual one."""
        mine = self._finished(car, track)
        lap = self._others(car, track, mine["length"]).get(name)
        if lap is None:
            raise ValueError("That lap is no longer there.")
        drawn = results.trace(lap, len(mine["laps"][0]["clock"]))
        return reference.compare(mine, lap, drawn)

    # Setup guide

    def _runs(self, car: str, track: str = "") -> list[dict]:
        """What is known about the files of one car that hold a setup, oldest first."""
        paths = self._paths()
        with self._lock:
            found = [self._scans[mark] for _, mark in paths.values() if mark in self._scans]
        found = [s for s in found if s["car"] == car and s["garage"]]
        if track:
            found = [s for s in found if s["track"] == track]
        return sorted(found, key=lambda s: s["recorded"])

    def _current(self, car: str, track: str) -> tuple[list[dict], dict]:
        """The runs at one track, and the one whose setup counts as the driver's own."""
        runs = self._runs(car, track)
        driven = [run for run in runs if run["times"]]
        if not driven:
            raise ValueError(f"There are no usable laps with a setup for the {car} at {track}.")
        return runs, driven[-1]

    def _open_trial(self, car: str, track: str) -> dict | None:
        here = (t for t in self._trials if (t["car"], t["track"]) == (car, track))
        return next((t for t in here if t["state"] == "open"), None)

    def guide(self, car: str, track: str) -> dict:
        """Setup advice for the setup last driven here, and any test under way."""
        if waiting := self.files()["waiting"]:  # this also starts reading any new files
            return {"waiting": waiting}
        runs, current = self._current(car, track)
        with self._lock:
            test = self._open_trial(car, track)
            done = [
                t
                for t in self._trials
                if (t["car"], t["track"], t["state"]) == (car, track, "done")
            ]
        mine = _setup_in(current)
        if test:
            mine = _setup_of(test["baseline"], car)
        problems = guide.advice(mine)
        tried = {
            t["fix"]["id"]: t["result"]
            for t in done
            if t["fix"] and not _setup_of(t["baseline"], car).changes(mine)
        }
        for problem in problems:
            for place in problem["places"]:
                for fix in place["fixes"]:
                    fix["tried"] = tried.get(fix["id"])
        same = [r["times"] for r in runs if not mine.changes(_setup_in(r))]
        try:
            visible = noise.measure(same).smallest_visible_gain(trial.GOAL["change"])
        except ValueError:
            visible = None
        others = {}
        for run in reversed(self._runs(car)):
            theirs = _setup_in(run)
            if mine.changes(theirs) and not any(
                not _setup_in(o).changes(theirs) for o in others.values()
            ):
                others[run["name"]] = run
        return {
            "car": car,
            "track": track,
            "setup": test["setup"] if test else current["setup"],
            "when": test["from"] if test else current["when"],
            "problems": problems,
            "visible": visible,
            "test": test and self._progress(test, runs),
            "done": [
                {
                    "what": t["fix"],
                    "name": t.get("name", ""),
                    "when": t["from"],
                    "result": t["result"],
                }
                for t in reversed(done)
            ],
            "others": [
                {"name": name, "setup": r["setup"], "track": r["track"], "when": r["when"]}
                for name, r in others.items()
            ]
            + [{"name": p.name, "setup": p.name} for p in sorted(self.sheets.iterdir())],
        }

    def _progress(self, test: dict, runs: list[dict]) -> dict:
        since = [
            trial.Run(run["when"], _setup_in(run), run["times"])
            for run in runs
            if run["recorded"] > test["after"]
        ]
        fix_id = test["fix"] and test["fix"]["id"]
        found = trial.judge(_setup_of(test["baseline"], test["car"]), fix_id, since)
        return {"fix": test["fix"], "from": test["from"], **found}

    def start_trial(self, car: str, track: str, fix_id: str) -> None:
        runs, current = self._current(car, track)
        whole = fix_id == trial.WHOLE
        chosen = None if whole else guide.fix(_setup_in(current), fix_id)
        with self._lock:
            if self._open_trial(car, track):
                raise ValueError("Finish or drop the test you have open first.")
            self._trials.append(
                {
                    "car": car,
                    "track": track,
                    "fix": chosen,  # None when it is a whole setup
                    "setup": current["setup"],
                    "from": current["when"],
                    "after": runs[-1]["recorded"],  # only files newer than this belong to it
                    "baseline": current["garage"],
                    "state": "open",
                }
            )
            _write_json(self.home / "tests.json", self._trials)

    def end_trial(self, car: str, track: str, keep: bool) -> None:
        """Closes the open test. With `keep`, its result is remembered."""
        runs = self._runs(car, track)
        with self._lock:
            test = self._open_trial(car, track)
            if not test:
                raise ValueError("There is no test open here.")
            if keep:
                found = self._progress(test, runs)
                if not found["verdict"]:
                    raise ValueError("There are too few laps to compare yet.")
                test |= {"state": "done", "result": found["verdict"] | {"laps": found["laps"]}}
                if found["other"]:
                    test["name"] = found["other"]["name"]
                    test["result"]["fuel"] = found["other"]["fuel"]
            else:
                self._trials.remove(test)
            _write_json(self.home / "tests.json", self._trials)

    def compare(self, car: str, track: str, name: str) -> dict:
        """The driver's setup next to one from another file or a garage export."""
        mine = _setup_in(self._current(car, track)[1])
        run = next((r for r in self._runs(car) if r["name"] == name), None)
        if run:
            return guide.compare(mine, _setup_in(run))
        if name not in {path.name for path in self.sheets.iterdir()}:
            raise ValueError("That setup is no longer there.")
        return guide.compare(mine, setups.load_html(self.sheets / name))

    # Results

    def _pick(self, car: str, track: str) -> list[tuple[Path, str]]:
        """The files to analyse: this track's first, then the car's other tracks, newest first."""
        paths = self._paths()
        with self._lock:
            mine = [
                (scan["track"] != track, path, mark)
                for path, mark in paths.values()
                if (scan := self._scans.get(mark)) and scan["car"] == car and scan["usable"]
            ]
        mine.sort(key=lambda item: item[0])  # keeps newest first within each group
        if not mine or mine[0][0]:
            raise ValueError(f"There are no usable laps for the {car} at {track}.")
        return [(path, mark) for _, path, mark in mine[:MAX_FILES]]

    def _key(self, car: str, track: str, files: list[tuple[Path, str]]) -> str:
        text = repr((FORMAT, car, track, sorted(mark for _, mark in files)))
        return f"{_slot(car, track)}{hashlib.sha256(text.encode()).hexdigest()[:24]}"

    def result(self, car: str, track: str, start: bool = False) -> dict:
        """A finished result, or how far along it is. `start` begins the work if needed."""
        files = self._pick(car, track)
        key = self._key(car, track, files)
        with self._lock:
            job = self._jobs.get(key)
            if job is None or job.state in ("ready", "failed"):
                if done := _read_json(self.finished / f"{key}.json", None):
                    return {"state": "ready", "result": done}
                if job and job.state == "ready":  # the stored result has been deleted since
                    job = None
                if start:
                    job = self._jobs[key] = Job()
                    self._queue.append((key, car, track, files))
                    self._start_worker()
            if job is None:
                return {"state": "new", "files": len(files)}
            return {"state": job.state, "step": job.step, "error": job.error, "files": len(files)}

    def _start_worker(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, daemon=True)
            self._worker.start()
        self._wake.notify()

    def _work(self) -> None:
        while True:
            with self._wake:
                while not self._queue:
                    self._wake.wait()
                key, car, track, files = self._queue.pop(0)
                job = self._jobs[key]
                job.state = "working"
            try:
                done = self._analyse(car, track, files, job)
                self._forget_results(car, track)  # older ones can't be reached any more
                _write_json(self.finished / f"{key}.json", done)
                job.state = "ready"
            except Exception as error:  # noqa: BLE001, the app shows it and the worker lives on
                job.error = str(error) or type(error).__name__
                job.state = "failed"

    def _analyse(self, car: str, track: str, files: list[tuple[Path, str]], job: Job) -> dict:
        def progress(step: str) -> None:
            job.step = step

        return self._run_study(analyse, track, [path for path, _ in files], progress=progress)


def analyse(track: str, files: list[Path], progress) -> dict:
    """Everything the app shows about one track, from the files of one car."""
    laps, setups = [], {}  # setups by run, since one setup can have several names
    for i, path in enumerate(files, 1):
        progress(f"Reading file {i} of {len(files)}")
        file = ibt.load(path, ibt.ANALYSIS_CHANNELS)
        laps += file.laps()
        if file.setup:
            setups[path.stem] = file.setup
    found = study(laps, track, setups.values(), progress, exact=True)
    progress("Drawing the results")
    out = results.payload(found, setups.get(found.best.run_id))
    return out | {"files": len(files)}


def _mark(name: str, stat: os.stat_result) -> str:
    return f"{name}|{stat.st_size}|{stat.st_mtime_ns}"


def _slot(car: str, track: str | None) -> str:
    """How the names of stored results for a car, or for a car at one track, begin."""
    parts = [car] if track is None else [car, track]
    return "".join(hashlib.sha256(part.encode()).hexdigest()[:12] + "-" for part in parts)


def _unread(name: str) -> dict:
    return {"name": name, "recorded": results.recorded(name),
            "when": results.run_label(Path(name).stem), "car": "", "track": "", "setup": "",
            "laps": 0, "usable": 0, "error": "", "garage": [], "times": []}  # fmt: skip


def scan(path: Path, name: str = "") -> dict:
    """The few facts about a file that the Files screen shows. `name` is its real name, if
    it is still being copied."""
    name = name or path.name
    out = _unread(name)
    try:
        file = ibt.load(path, ibt.ANALYSIS_CHANNELS)
        laps = file.laps()
        good = usable(laps)
    except READ_ERRORS as error:
        out["error"] = "This file is damaged."
        if isinstance(error, ValueError):
            out["error"] = str(error).replace(path.name, name)
        return out
    setup = file.setup.name if file.setup else ""
    return out | {
        "car": file.car,
        "track": file.track,
        "setup": re.split(r"[\\/]", setup)[-1],
        "laps": len(laps),
        "usable": len(good),
        "garage": [[s.section, s.name, s.text] for s in file.setup.settings] if file.setup else [],
        "times": [lap.lap_time for lap in good],
    }


def _setup_of(rows: list[list[str]], car: str, name: str = "") -> setups.Setup:
    return setups.Setup(car, name, "", [setups.Setting(*row) for row in rows])


def _setup_in(run: dict) -> setups.Setup:
    return _setup_of(run["garage"], run["car"], run["setup"])


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, value) -> None:
    """Replaces the file in one step, so a crash cannot leave half of one behind."""
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value, allow_nan=False, separators=(",", ":")), "utf-8")
    part.replace(path)
