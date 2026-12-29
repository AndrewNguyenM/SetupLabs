"""SetupLabs as a website: the same app, with an account and a private library for each user.

Run it with gunicorn, in one process, behind a host that provides HTTPS. See HOSTING.md.
"""

from __future__ import annotations

import json
import os
import shutil
import smtplib
import ssl
import sys
import threading
import traceback
from email.message import EmailMessage
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from ipaddress import ip_address, ip_network
from pathlib import Path
from urllib.parse import urlsplit

from .accounts import LINK_S, SESSION_S, Accounts, Full, Limit, clean_email
from .apart import Apart
from .app import POLICY, TYPES, Refused, answer, web_pages
from .library import Library

COOKIE = "__Host-setuplabs"  # browsers only take this name over HTTPS, and only from this site
GB = 1 << 30
MAX_FILE = GB // 2
MAX_FILES = 500
MAX_BODY = 4096
SPARE = GB // 2  # disk that is never filled, so results can still be written
STALLED_S = 60  # an upload that sends nothing for this long is dropped
QUARTER_HOUR, HOUR, DAY = 900, 3600, 86400


class Hosted:
    """A WSGI application. `send` takes an address, a subject and a text, and emails them."""

    def __init__(
        self,
        home: Path,
        address: str,
        send,
        admin: str = "",
        max_users: int = 50,
        space: int = 3 * GB,
        ip_header: str = "",
        read=None,
        study=None,
    ):
        url = urlsplit(address)
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("The site's address must start with https://")
        self.address = address.rstrip("/")
        self.home, self.send, self.space = home, send, space
        self.admin = clean_email(admin) if admin else ""
        self._ip_key = "HTTP_" + ip_header.upper().replace("-", "_") if ip_header else "REMOTE_ADDR"
        self.folders = home / "users"
        self.folders.mkdir(parents=True, exist_ok=True)
        for part in self.folders.rglob("*.part"):  # cut off when the server last stopped
            part.unlink(missing_ok=True)
        self.accounts = Accounts(home / "accounts.sqlite", max_users)
        self.pages = web_pages()
        # One analysis at a time over all users, because each can take 1 GB.
        self._read, self._study = read or Apart(60), study or Apart(600)
        self._libraries: dict[int, Library] = {}
        self._changing: dict[int, threading.Lock] = {}  # held while a user's files change
        self._lock = threading.Lock()
        self._wrong_here = Limit(30, QUARTER_HOUR)
        self._wrong_there = Limit(30, QUARTER_HOUR)
        self._asked_here = Limit(10, HOUR)
        self._asked_there = Limit(3, HOUR)
        self._asked = Limit(300, DAY)  # Gmail stops at 500

    # Requests

    def __call__(self, environ, start_response):
        method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "/")
        headers = []
        try:
            if not path.startswith("/api/"):
                kind, body = self._page(method, path)
            else:
                kind = "application/json"
                found = self._api(environ, method, path, headers)
                body = json.dumps(found, allow_nan=False).encode()
            status = HTTPStatus.OK
        except Refused as error:
            kind, status = "application/json", error.status
            body = json.dumps({"error": str(error)}).encode()
        except Exception:  # noqa: BLE001, the log gets the details and the person does not
            traceback.print_exc()
            kind, status = "application/json", HTTPStatus.INTERNAL_SERVER_ERROR
            body = json.dumps({"error": "Something went wrong here. Try again."}).encode()
        headers += [
            ("Content-Type", kind),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("Content-Security-Policy", POLICY),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Strict-Transport-Security", "max-age=31536000"),
        ]
        start_response(f"{status.value} {status.phrase}", headers)
        return [b"" if method == "HEAD" else body]

    def _page(self, method: str, path: str) -> tuple[str, bytes]:
        if path == "/health":
            self.accounts.users()
            return "text/plain", b"ok"
        name = "index.html" if path == "/" else path[1:]
        if method not in ("GET", "HEAD") or name not in self.pages:
            raise Refused(HTTPStatus.NOT_FOUND, "There is nothing here.")
        return TYPES[Path(name).suffix], self.pages[name]

    def _api(self, environ, method: str, path: str, headers: list):
        if method not in ("GET", "POST"):
            raise Refused(HTTPStatus.METHOD_NOT_ALLOWED, "There is nothing here.")
        # Another website can make a browser send a plain form here, but not this header.
        if method == "POST" and environ.get("HTTP_X_SETUPLABS") != "1":
            raise Refused(HTTPStatus.FORBIDDEN, "This request did not come from the app.")
        token = _token(environ)
        user = self.accounts.user(token) if token else None
        if method == "GET" and path == "/api/session":
            if user:  # again, so that the browser keeps it for as long as the server does
                headers.append(_cookie(token, SESSION_S))
            return self._about(user)
        if method == "POST" and path == "/api/link":
            return self._send_link(environ)
        if method == "POST" and path == "/api/password":
            return self._set_password(environ, headers)
        if method == "POST" and path == "/api/signin":
            return self._sign_in(environ, headers)
        if not user:
            raise Refused(HTTPStatus.UNAUTHORIZED, "Sign in first.")
        if method == "POST" and path == "/api/signout":
            self.accounts.end_session(token)
            headers.append(_cookie("", 0))
            return None
        if method == "POST" and path == "/api/account/remove":
            self._check_password(environ, user["email"], _body(environ).get("password"))
            self._remove(user["id"])
            headers.append(_cookie("", 0))
            return None
        if path.startswith("/api/users"):
            return self._users(environ, method, path, user)
        return self._use_library(environ, method, path, user)

    def _about(self, user: dict | None) -> dict:
        if not user:
            return {"hosted": True, "email": None}
        return {
            "hosted": True,
            "email": user["email"],
            "admin": user["email"] == self.admin,
            "used": _size(self._folder(user["id"])),
            "space": self.space,
        }

    # Accounts

    def _from(self, environ) -> str:
        """Who is asking, for counting. One home can hold a whole /64 of IPv6 addresses."""
        text = environ.get(self._ip_key, "")
        try:
            address = ip_address(text)
        except ValueError:
            return text
        return str(ip_network((address, 64), strict=False)) if address.version == 6 else text

    def _send_link(self, environ) -> None:
        """The answer is the same whether or not the address has an account."""
        email = _email(_body(environ).get("email"))
        if not self._asked_here.take(self._from(environ)) or not self._asked_there.take(email):
            raise Refused(
                HTTPStatus.TOO_MANY_REQUESTS,
                "Too many emails asked for. Check your spam folder, or try again in an hour.",
            )
        if not self._asked.take("all"):
            raise Refused(HTTPStatus.TOO_MANY_REQUESTS, "Too many emails today. Try tomorrow.")
        try:
            token = self.accounts.link(email)
        except Full:
            subject = "SetupLabs is full"
            text = "Thanks for your interest. There is no room for new users right now."
        else:
            subject = "Your SetupLabs link"
            text = (  # what follows # stays in the browser, so it reaches no server's logs
                "Open this link to choose your SetupLabs password:\n\n"
                f"{self.address}/#/password?{token}\n\n"
                f"It works once, for {LINK_S // 60} minutes. "
                "If you didn't ask for it, ignore this email and nothing will change."
            )
        try:
            self.send(email, subject, text)
        except (OSError, smtplib.SMTPException) as error:
            print(f"An email could not be sent: {type(error).__name__}", file=sys.stderr)
            raise Refused(
                HTTPStatus.SERVICE_UNAVAILABLE, "The email could not be sent. Try again later."
            ) from None

    def _set_password(self, environ, headers: list) -> None:
        sent = _body(environ)
        if not self._wrong_here.take(self._from(environ)):
            raise Refused(HTTPStatus.TOO_MANY_REQUESTS, "Too many tries. Wait 15 minutes.")
        try:
            user = self.accounts.use_link(str(sent.get("token", "")), sent.get("password"))
        except Full:
            raise Refused(HTTPStatus.FORBIDDEN, "There is no room for new users now.") from None
        except ValueError as error:
            raise Refused(HTTPStatus.BAD_REQUEST, str(error)) from None
        headers.append(_cookie(self.accounts.start_session(user["id"]), SESSION_S))

    def _sign_in(self, environ, headers: list) -> None:
        sent = _body(environ)
        user = self._check_password(environ, _email(sent.get("email")), sent.get("password"))
        headers.append(_cookie(self.accounts.start_session(user["id"]), SESSION_S))

    def _check_password(self, environ, email: str, password) -> dict:
        here = self._from(environ)
        if self._wrong_here.reached(here) or self._wrong_there.reached(email):
            raise Refused(HTTPStatus.TOO_MANY_REQUESTS, "Too many tries. Wait 15 minutes.")
        user = self.accounts.check(email, password)
        if not user:
            self._wrong_here.take(here)
            self._wrong_there.take(email)
            raise Refused(HTTPStatus.FORBIDDEN, "That email and password don't match.")
        return user

    def _remove(self, user_id: int) -> None:
        """Deletes a user and everything they added."""
        self.accounts.remove(user_id)  # first, so that nothing new can be started
        with self._change(user_id, wait=True):
            with self._lock:
                self._libraries.pop(user_id, None)
            shutil.rmtree(self._folder(user_id), ignore_errors=True)

    def _users(self, environ, method: str, path: str, user: dict):
        if user["email"] != self.admin:
            raise Refused(HTTPStatus.NOT_FOUND, "There is nothing here.")
        if (method, path) == ("GET", "/api/users"):
            users = self.accounts.users()
            for found in users:
                found["used"] = _size(self._folder(found["id"]))
            return {"users": users, "most": self.accounts.max_users}
        if (method, path) == ("POST", "/api/users/remove"):
            wanted = _body(environ).get("id")
            if wanted == user["id"]:
                raise Refused(HTTPStatus.BAD_REQUEST, "Delete your own account on this screen.")
            if wanted not in {found["id"] for found in self.accounts.users()}:
                raise Refused(HTTPStatus.NOT_FOUND, "That user is no longer there.")
            return self._remove(wanted)
        raise Refused(HTTPStatus.NOT_FOUND, "There is nothing here.")

    # Libraries

    def _folder(self, user_id: int) -> Path:
        return self.folders / str(int(user_id))

    def _library(self, user_id: int) -> Library:
        with self._lock:
            if user_id not in self._libraries:
                home = self._folder(user_id)
                # There is no telemetry folder to watch here, only files that were added.
                self._libraries[user_id] = Library(
                    home / "none", home, read=self._read, study=self._study
                )
            return self._libraries[user_id]

    def _change(self, user_id: int, wait: bool = False):
        with self._lock:
            lock = self._changing.setdefault(user_id, threading.Lock())
        if wait:
            return lock
        if lock.locked():
            raise Refused(HTTPStatus.CONFLICT, "Another file is still being added. Wait for it.")
        return lock

    def _use_library(self, environ, method: str, path: str, user: dict):
        library = self._library(user["id"])
        query, length = environ.get("QUERY_STRING", ""), environ.get("CONTENT_LENGTH", "")
        if path not in ("/api/files", "/api/files/remove") or method == "GET":
            found = answer(library, method, path, query)
            if path == "/api/files":
                found |= {"folder": "", "folderFound": False}
            return found
        with self._change(user["id"]):
            if not self.accounts.exists(user["id"]):  # removed while this request waited
                raise Refused(HTTPStatus.UNAUTHORIZED, "Sign in first.")
            if path == "/api/files":
                self._check_room(user["id"], int(length) if length.isdecimal() else 0)
                if connection := environ.get("gunicorn.socket"):
                    connection.settimeout(STALLED_S)
            return answer(library, method, path, query, environ["wsgi.input"], length)

    def _check_room(self, user_id: int, size: int) -> None:
        def refuse(message: str):
            raise Refused(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, message)

        folder = self._folder(user_id)
        if size > MAX_FILE:
            refuse(f"Files can be at most {MAX_FILE >> 20} MB.")
        if _size(folder) + size > self.space:
            refuse("Your space is full. Remove files you no longer need.")
        kept = sum(1 for part in ("added", "setups", "laps") for _ in (folder / part).iterdir())
        if kept >= MAX_FILES:
            refuse(f"You can keep at most {MAX_FILES} files. Remove some first.")
        if shutil.disk_usage(folder).free < size + SPARE:
            print("The disk is nearly full, so an upload was refused.", file=sys.stderr)
            refuse("SetupLabs has no space left right now. Try again later.")


def _size(folder: Path) -> int:
    total = 0
    for path in folder.rglob("*"):
        try:
            total += path.stat().st_size
        except OSError:
            pass  # removed while looking
    return total


def _email(text) -> str:
    try:
        return clean_email(text)
    except ValueError as error:
        raise Refused(HTTPStatus.BAD_REQUEST, str(error)) from None


def _body(environ) -> dict:
    length = environ.get("CONTENT_LENGTH", "")
    size = int(length) if length.isdecimal() else 0
    try:
        if not 0 < size <= MAX_BODY:
            raise ValueError
        sent = json.loads(environ["wsgi.input"].read(size))
        if not isinstance(sent, dict):
            raise TypeError
    except (ValueError, TypeError, RecursionError):
        raise Refused(HTTPStatus.BAD_REQUEST, "That request made no sense.") from None
    return sent


def _token(environ) -> str:
    try:
        sent = SimpleCookie(environ.get("HTTP_COOKIE", "")).get(COOKIE)
    except CookieError:
        return ""
    return sent.value if sent else ""


def _cookie(value: str, lasts: int) -> tuple[str, str]:
    flags = "Path=/; Secure; HttpOnly; SameSite=Lax"
    return "Set-Cookie", f"{COOKIE}={value}; Max-Age={lasts}; {flags}"


def mailer(host: str, user: str, password: str, sender: str):
    """Sends through an email account, such as Gmail with an app password."""

    def send(to: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = f"SetupLabs <{sender}>", to, subject
        message.set_content(text)
        with smtplib.SMTP(host, 587, timeout=20) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(user, password)
            server.send_message(message)

    return send


def create() -> Hosted:
    """The site, from the environment variables that HOSTING.md lists."""

    def need(name: str) -> str:
        if value := os.environ.get(name, "").strip():
            return value
        sys.exit(f"Set the environment variable {name}.")

    user = need("MAIL_USER")
    return Hosted(
        Path(os.environ.get("SETUPLABS_HOME", "/data")),
        need("SETUPLABS_ADDRESS"),
        mailer(
            os.environ.get("MAIL_HOST") or "smtp.gmail.com",
            user,
            need("MAIL_PASSWORD"),
            os.environ.get("MAIL_FROM") or user,
        ),
        admin=need("SETUPLABS_ADMIN"),
        max_users=int(os.environ.get("SETUPLABS_MAX_USERS") or 50),
        space=int(float(os.environ.get("SETUPLABS_GB_EACH") or 3) * GB),
        ip_header=os.environ.get("SETUPLABS_IP_HEADER", ""),
    )
