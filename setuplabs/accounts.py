"""Who may sign in to a hosted SetupLabs: users, their sessions and the links they are emailed.

There is one way to get a password, for new and returning users alike: ask for a link, open it
from your inbox, choose a password. So an address is always proven before an account exists.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path

SESSION_S = 30 * 86400
LINK_S = 3600
MIN_PASSWORD, MAX_PASSWORD = 10, 200
_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z0-9-]{2,63}")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,  -- never used twice, because it names a folder
    email TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, password BLOB NOT NULL,
    joined REAL NOT NULL, seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    token BLOB PRIMARY KEY, user INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    ends REAL NOT NULL);
CREATE TABLE IF NOT EXISTS links (
    token BLOB PRIMARY KEY, email TEXT NOT NULL, ends REAL NOT NULL);
"""


class Full(Exception):
    """There is no room for another user."""


class Limit:
    """Allows so many events per key in a stretch of time."""

    def __init__(self, most: int, seconds: float):
        self.most, self.seconds = most, seconds
        self._seen: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def reached(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) >= self.most

    def take(self, key: str) -> bool:
        """Counts one event. False, and not counted, if there have been too many."""
        with self._lock:
            recent = self._recent(key)
            if len(recent) >= self.most:
                return False
            recent.append(time.monotonic())
            self._seen[key] = recent
            return True

    def _recent(self, key: str) -> deque[float]:
        now = time.monotonic()
        if len(self._seen) > 10_000:  # forget keys that no longer matter
            self._seen = {k: t for k, t in self._seen.items() if t[-1] > now - self.seconds}
        times = self._seen.get(key, deque())
        while times and times[0] <= now - self.seconds:
            times.popleft()
        return times


def clean_email(text) -> str:
    email = text.strip().lower() if isinstance(text, str) else ""
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        raise ValueError("That doesn't look like an email address.")
    return email


def _digest(token: str) -> bytes:
    """Only this is stored, so a leaked database holds nothing that signs anyone in."""
    return hashlib.sha256(token.encode()).digest()


class Accounts:
    def __init__(self, path: Path, max_users: int):
        self.max_users = max_users
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)
        self._lock = threading.RLock()
        self._hashing = threading.Semaphore(2)  # each takes 16 MB and a while

    def _hash(self, password: str, salt: bytes) -> bytes:
        with self._hashing:
            return hashlib.scrypt(password.encode("utf-8", "replace"), salt=salt, n=2**14, r=8, p=5)

    def _one(self, sql: str, *values) -> dict | None:
        with self._lock:
            row = self._db.execute(sql, values).fetchone()
        return dict(row) if row else None

    # Links

    def link(self, email: str) -> str:
        """A token that lets whoever reads this inbox choose a password."""
        with self._lock, self._db:
            if not self._one("SELECT 1 FROM users WHERE email = ?", email):
                self._check_room()
            now, token = time.time(), secrets.token_urlsafe(32)
            self._db.execute("DELETE FROM links WHERE ends < ?", (now,))
            self._db.execute(
                "INSERT INTO links VALUES (?, ?, ?)", (_digest(token), email, now + LINK_S)
            )
        return token

    def _check_room(self) -> None:
        if self._one("SELECT count(*) AS n FROM users")["n"] >= self.max_users:
            raise Full

    def use_link(self, token: str, password) -> dict:
        """Sets the password, creating the account if it is new. Ends every other session."""
        if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
            raise ValueError(f"Use a password of at least {MIN_PASSWORD} characters.")
        used = "This link has expired or has been used. Ask for a new one."
        find = "SELECT email FROM links WHERE token = ? AND ends > ?"
        if not self._one(find, _digest(token), time.time()):  # before the slow part
            raise ValueError(used)
        salt = secrets.token_bytes(16)
        hashed = self._hash(password, salt)
        with self._lock, self._db:
            now = time.time()
            link = self._one(find, _digest(token), now)
            if not link:
                raise ValueError(used)
            email = link["email"]
            if password.strip().lower() == email:
                raise ValueError("Your password can't be your email address.")
            user = self._one("SELECT id FROM users WHERE email = ?", email)
            if user:
                self._db.execute(
                    "UPDATE users SET salt = ?, password = ? WHERE id = ?",
                    (salt, hashed, user["id"]),
                )
                self._db.execute("DELETE FROM sessions WHERE user = ?", (user["id"],))
            else:
                self._check_room()
                self._db.execute(
                    "INSERT INTO users (email, salt, password, joined, seen) VALUES (?,?,?,?,?)",
                    (email, salt, hashed, now, now),
                )
            self._db.execute("DELETE FROM links WHERE email = ?", (email,))
            return self._one("SELECT id, email FROM users WHERE email = ?", email)

    # Signing in

    def check(self, email: str, password) -> dict | None:
        """The user, if the password is right. Takes as long when there is no such user."""
        user = self._one("SELECT * FROM users WHERE email = ?", email)
        if not isinstance(password, str) or len(password) > MAX_PASSWORD:
            return None
        hashed = self._hash(password, user["salt"] if user else b"nobody")
        if user and hmac.compare_digest(hashed, user["password"]):
            return {"id": user["id"], "email": user["email"]}
        return None

    def start_session(self, user_id: int) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self._lock, self._db:
            self._db.execute("DELETE FROM sessions WHERE ends < ?", (now,))
            self._db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?)", (_digest(token), user_id, now + SESSION_S)
            )
        return token

    def user(self, token: str) -> dict | None:
        """Whose session this is. Using it keeps it alive."""
        found = self._one(
            "SELECT id, email, seen, ends FROM sessions JOIN users ON id = user WHERE token = ?",
            _digest(token),
        )
        now = time.time()
        if not found or found["ends"] < now:
            return None
        if found["seen"] < now - 3600 or found["ends"] < now + SESSION_S - 86400:
            with self._lock, self._db:
                self._db.execute("UPDATE users SET seen = ? WHERE id = ?", (now, found["id"]))
                self._db.execute(
                    "UPDATE sessions SET ends = ? WHERE token = ?",
                    (now + SESSION_S, _digest(token)),
                )
        return {"id": found["id"], "email": found["email"]}

    def end_session(self, token: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM sessions WHERE token = ?", (_digest(token),))

    # Looking after them

    def users(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, email, joined, seen FROM users ORDER BY joined")
            return [dict(row) for row in rows]

    def exists(self, user_id: int) -> bool:
        return self._one("SELECT 1 FROM users WHERE id = ?", user_id) is not None

    def remove(self, user_id: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                "DELETE FROM links WHERE email = (SELECT email FROM users WHERE id = ?)", (user_id,)
            )
            self._db.execute("DELETE FROM users WHERE id = ?", (user_id,))
