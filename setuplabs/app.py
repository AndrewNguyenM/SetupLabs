"""The app: a small web server that only this computer can reach, and the page it serves."""

from __future__ import annotations

import json
import sys
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .library import Library, telemetry_folder

PORT = 8765
MAX_UPLOAD = 4 << 30
TYPES = {  # stated here because Windows can have its own, wrong, idea of these
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class Refused(Exception):
    """An answer other than yes, with words for the person."""

    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


# What the app can ask about one car and track, and which other values each question needs.
READS = {
    "/api/guide": (Library.guide,),
    "/api/references": (Library.references,),
    "/api/reference": (Library.reference, "with"),
    "/api/compare": (Library.compare, "with"),
    "/api/result": (Library.result,),
}
WRITES = {
    "/api/test/start": (Library.start_trial, "fix"),
    "/api/test/finish": (partial(Library.end_trial, keep=True),),
    "/api/test/drop": (partial(Library.end_trial, keep=False),),
    "/api/result": (partial(Library.result, start=True),),
}


def answer(library: Library, method: str, path: str, query: str, body=None, length: str = ""):
    """Answers one request to the app's API, wherever the app is running."""
    asked = {name: values[0] for name, values in parse_qs(query).items()}
    if (method, path) == ("GET", "/api/files"):
        return library.files()
    if (method, path) == ("POST", "/api/files"):
        return _add(library, asked.get("name", ""), body, length)
    if (method, path) == ("POST", "/api/files/remove"):
        try:
            return library.remove(asked.get("name", ""))
        except ValueError as error:
            raise Refused(HTTPStatus.NOT_FOUND, str(error)) from None
    work, *names = (READS if method == "GET" else WRITES).get(path, (None,))
    if not work:
        raise Refused(HTTPStatus.NOT_FOUND, "There is nothing here.")
    try:
        values = [asked[name] for name in ("car", "track", *names)]
    except KeyError:
        raise Refused(HTTPStatus.BAD_REQUEST, "Pick a car and a track.") from None
    try:
        return work(library, *values)
    except ValueError as error:
        raise Refused(HTTPStatus.NOT_FOUND, str(error)) from None


def _add(library: Library, name: str, body, length: str) -> dict:
    size = int(length) if length.isdecimal() else 0
    if not 0 < size <= MAX_UPLOAD:
        raise Refused(HTTPStatus.BAD_REQUEST, "The file is empty or too large.")
    try:
        return library.add(name, body, size)
    except ValueError as error:
        raise Refused(HTTPStatus.BAD_REQUEST, str(error)) from None
    except OSError as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        raise Refused(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            f"The file could not be saved: {error.strerror or 'the connection was lost'}.",
        ) from None


def web_pages() -> dict[str, bytes]:
    web = files("setuplabs") / "web"
    return {p.name: p.read_bytes() for p in web.iterdir() if Path(p.name).suffix in TYPES}


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if not self._is_local():
            return
        url = urlsplit(self.path)
        if url.path == "/api/session":
            self._json({"hosted": False})
        elif url.path.startswith("/api/"):
            self._answer("GET", url)
        else:
            self._page("index.html" if url.path == "/" else url.path[1:])

    def do_POST(self):
        # Another website can make a browser send a plain form here, but not this header.
        if self._is_local() and self._is_from_app():
            self._answer("POST", urlsplit(self.path))

    def _is_local(self) -> bool:
        """Turns away requests a website made by pointing its own name at this computer."""
        port = self.server.server_port
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._fail(HTTPStatus.FORBIDDEN, "Open the app at the address it printed.")
        return False

    def _is_from_app(self) -> bool:
        if self.headers.get("X-SetupLabs") == "1":
            return True
        self._fail(HTTPStatus.FORBIDDEN, "This request did not come from the app.")
        return False

    def _answer(self, method: str, url) -> None:
        size = self.headers.get("Content-Length", "")
        try:
            found = answer(self.server.library, method, url.path, url.query, self.rfile, size)
        except Refused as error:
            self._fail(error.status, str(error))
        else:
            self._json(found)

    def _page(self, name: str) -> None:
        body = self.server.pages.get(name)
        if body is None:
            self._fail(HTTPStatus.NOT_FOUND, "There is nothing here.")
        else:
            self._send(HTTPStatus.OK, TYPES[Path(name).suffix], body)

    def _json(self, value, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, "application/json", json.dumps(value, allow_nan=False).encode())

    def _fail(self, status: HTTPStatus, message: str) -> None:
        self.close_connection = True  # an unread upload would be taken for the next request
        self._json({"error": message}, status)

    def _send(self, status: HTTPStatus, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # the terminal is for the person, not for a line per request


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let a second copy share the port of a running one.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, library: Library, port: int = PORT):
        self.library = library
        self.pages = web_pages()
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"


def run(folder: str | None, home: str | None, port: int, open_browser: bool = True) -> None:
    library = Library(
        Path(folder) if folder else telemetry_folder(),
        Path(home) if home else Path.home() / ".setuplabs",
    )
    try:
        server = Server(library, port)
    except OSError:
        server = Server(library, 0)  # the usual port is taken, so let the system pick one
    print(f"SetupLabs is running at {server.address}")
    print(f"Reading telemetry from {library.folder}")
    if not library.folder.is_dir():
        print("That folder does not exist. Use --folder, or add files in the app.")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.3, webbrowser.open, [server.address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
