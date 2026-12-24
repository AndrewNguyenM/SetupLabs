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

from . import ibt, results
from .lap import usable
from .report import study

FORMAT = 1  # raise this when a stored result would no longer fit the app
MAX_FILES = 20  # telemetry files one analysis reads. More add minutes and little accuracy
QUIET_S = 20  # a file touched more recently than this may still be recording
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


class Library:
    """Reads files on one background thread and analyses them on another.

    Everything it keeps goes in `home`, on this computer: added files, a summary of each
    file and finished results. Nothing is ever written to the telemetry folder.
    """

    def __init__(self, folder: Path, home: Path, quiet: float = QUIET_S):
        self.folder, self.home, self.quiet = folder, home, quiet
        self.added = home / "added"
        self.finished = home / "results"
        for path in (self.added, self.finished):
            path.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._scans: dict[str, dict] = _read_json(home / "files.json", {})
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
                found[path.name] = (
                    stat.st_mtime,
                    path,
                    f"{path.name}|{stat.st_size}|{stat.st_mtime_ns}",
                )
        ordered = sorted(found.items(), key=lambda item: item[1][0], reverse=True)
        return {name: (path, mark) for name, (_, path, mark) in ordered}

    def files(self) -> dict:
        """What is known about every file. Starts reading any that are new."""
        paths = self._paths()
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
            "files": known,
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
                        _write_json(self.home / "files.json", self._scans)
                        return
                path, mark = new[0]
                found = scan(path)
                with self._lock:
                    self._scans[mark] = found
        finally:
            with self._lock:
                self._scanning = False

    def add(self, name: str, source, size: int) -> dict:
        """Copies in one file from the app's file picker, and rejects it if it can't be read."""
        name = re.sub(r"[^\w .()\-]", "_", re.split(r"[\\/]", name)[-1]).strip(" .")
        if not name.lower().endswith(".ibt"):
            raise ValueError("Only .ibt files can be added.")
        part = self.added / f"{name}.{threading.get_ident()}.part"
        try:
            with part.open("wb") as out:
                while size > 0 and (block := source.read(min(size, 1 << 20))):
                    out.write(block)
                    size -= len(block)
            if size:
                raise ValueError("The file did not arrive whole. Try adding it again.")
            found = scan(part, name)
            if found["error"]:
                raise ValueError(found["error"])
            part.replace(self.added / name)
        finally:
            part.unlink(missing_ok=True)
        return found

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
        return hashlib.sha256(text.encode()).hexdigest()[:24]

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
                _write_json(self.finished / f"{key}.json", done)
                job.state = "ready"
            except Exception as error:  # noqa: BLE001, the app shows it and the worker lives on
                job.error = str(error) or type(error).__name__
                job.state = "failed"

    def _analyse(self, car: str, track: str, files: list[tuple[Path, str]], job: Job) -> dict:
        laps, setups = [], {}  # setups by run, since one setup can have several names
        for i, (path, _) in enumerate(files, 1):
            job.step = f"Reading file {i} of {len(files)}"
            file = ibt.load(path, ibt.ANALYSIS_CHANNELS)
            laps += file.laps()
            if file.setup:
                setups[path.stem] = file.setup

        def progress(step: str) -> None:
            job.step = step

        found = study(laps, track, setups.values(), progress, exact=True)
        progress("Drawing the results")
        out = results.payload(found, setups.get(found.best.run_id))
        return out | {"files": len(files)}


def scan(path: Path, name: str = "") -> dict:
    """The few facts about a file that the Files screen shows. `name` is its real name, if
    it is still being copied."""
    name = name or path.name
    out = {"name": name, "recorded": results.recorded(name), "when": "", "car": "",
           "track": "", "setup": "", "laps": 0, "usable": 0, "error": ""}  # fmt: skip
    out["when"] = results.run_label(Path(name).stem)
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
    }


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
