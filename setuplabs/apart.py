"""Runs work on strangers' files in a process of its own.

A file made to crash the reader, fill the memory or never finish then costs its sender an error
message, and nobody else notices.
"""

from __future__ import annotations

import multiprocessing
import sys
import threading
import traceback
from pathlib import Path

_context = multiprocessing.get_context("forkserver" if sys.platform == "linux" else "spawn")


class Apart:
    """Calls a function in a child process, at most `at_once` of them at any time."""

    def __init__(self, seconds: float, at_once: int = 1):
        self.seconds = seconds
        self._turn = threading.Semaphore(at_once)
        if sys.platform == "linux":
            _context.set_forkserver_preload(["setuplabs.library"])  # loaded once, not every time

    def __call__(self, work, *args, progress=None):
        with self._turn:
            ours, theirs = _context.Pipe(duplex=False)
            child = _context.Process(
                target=_child, args=(theirs, work, args, progress is not None), daemon=True
            )
            child.start()
            theirs.close()
            timer = threading.Timer(self.seconds, child.kill)
            timer.daemon = True
            timer.start()
            try:
                while True:
                    kind, value = ours.recv()
                    if kind == "step":
                        progress(value)
                    elif kind == "done":
                        return value
                    else:
                        raise ValueError(value)
            except EOFError:
                raise ValueError("This took too much time or memory, so it was stopped.") from None
            finally:
                timer.cancel()
                child.kill()
                child.join()
                child.close()
                ours.close()


def _child(pipe, work, args, wants_steps: bool) -> None:
    try:  # if memory runs out, Linux should stop this process and not the server
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    try:
        steps = {"progress": lambda step: pipe.send(("step", step))} if wants_steps else {}
        pipe.send(("done", work(*args, **steps)))
    except ValueError as error:  # these are written for the person to read
        pipe.send(("failed", str(error)))
    except BaseException:  # noqa: BLE001, whatever it was, the server must hear of it
        traceback.print_exc()
        pipe.send(("failed", "Something in these files could not be handled."))
