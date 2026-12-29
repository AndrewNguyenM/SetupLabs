"""The app: a small web server that only this computer can reach, and the page it serves."""

from __future__ import annotations

import json
import sys
import threading
import webbrowser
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


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if not self._is_local():
            return
        url = urlsplit(self.path)
        if url.path == "/api/files":
            self._json(self.server.library.files())
        elif url.path == "/api/result":
            self._result(url.query, start=False)
        elif url.path == "/api/guide":
            self._ask(url.query, self.server.library.guide)
        elif url.path == "/api/references":
            self._ask(url.query, self.server.library.references)
        elif url.path == "/api/reference":
            self._ask(url.query, self.server.library.reference, "with")
        elif url.path == "/api/compare":
            self._ask(url.query, self.server.library.compare, "with")
        else:
            self._page("index.html" if url.path == "/" else url.path[1:])

    def do_POST(self):
        # Another website can make a browser send a plain form here, but not this header.
        if not self._is_local() or not self._is_from_app():
            return
        url = urlsplit(self.path)
        if url.path == "/api/files":
            self._add(url.query)
        elif url.path == "/api/result":
            self._result(url.query, start=True)
        elif url.path == "/api/test/start":
            self._ask(url.query, self.server.library.start_trial, "fix")
        elif url.path == "/api/test/finish":
            self._ask(url.query, lambda car, track: self.server.library.end_trial(car, track, True))
        elif url.path == "/api/test/drop":
            self._ask(
                url.query, lambda car, track: self.server.library.end_trial(car, track, False)
            )
        else:
            self._fail(HTTPStatus.NOT_FOUND, "There is nothing here.")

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

    def _result(self, query: str, start: bool) -> None:
        self._ask(query, lambda car, track: self.server.library.result(car, track, start))

    def _ask(self, query: str, answer, *names: str) -> None:
        """Answers a question about one car and track, and any other values it needs."""
        asked = parse_qs(query)
        try:
            values = [asked[name][0] for name in ("car", "track", *names)]
        except KeyError:
            self._fail(HTTPStatus.BAD_REQUEST, "Pick a car and a track.")
            return
        try:
            self._json(answer(*values))
        except ValueError as error:
            self._fail(HTTPStatus.NOT_FOUND, str(error))

    def _add(self, query: str) -> None:
        name = parse_qs(query).get("name", [""])[0]
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 < size <= MAX_UPLOAD:
            self._fail(HTTPStatus.BAD_REQUEST, "The file is empty or too large.")
            return
        try:
            self._json(self.server.library.add(name, self.rfile, size))
        except ValueError as error:
            self._fail(HTTPStatus.BAD_REQUEST, str(error))
        except OSError as error:
            self._fail(HTTPStatus.INTERNAL_SERVER_ERROR, f"The file could not be saved: {error}")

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
        web = files("setuplabs") / "web"
        self.pages = {p.name: p.read_bytes() for p in web.iterdir() if Path(p.name).suffix in TYPES}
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
