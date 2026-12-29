import io
import json
import re
import time
from urllib.parse import urlencode

import pytest
from test_importers import INFO, ibt_session, write_ibt

from setuplabs import accounts, hosted
from setuplabs.apart import Apart
from setuplabs.library import run_here

GOOD = "correct horse"
CAR = urlencode({"car": "Test GT3", "track": "Circuit de Spa"})


class Browser:
    """Keeps a cookie, like a browser does."""

    def __init__(self, site, ip="192.0.2.1"):
        self.site, self.ip, self.cookie = site, ip, ""

    def ask(self, method, path, body=b"", ours=True, **more):
        path, _, query = path.partition("?")
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
            "HTTP_COOKIE": f"{hosted.COOKIE}={self.cookie}",
            "HTTP_X_CLIENT": self.ip,
        } | more
        if ours:
            environ["HTTP_X_SETUPLABS"] = "1"
        got = {}

        def start(status, headers):
            got["status"] = int(status.split()[0])
            for name, value in headers:
                if name == "Set-Cookie":
                    assert "Secure; HttpOnly; SameSite=Lax" in value
                    self.cookie = re.match(r"[^=]+=([^;]*)", value)[1]

        text = b"".join(self.site(environ, start))
        return got["status"], json.loads(text) if path.startswith("/api/") else text

    def join(self, email, password=GOOD):
        assert self.ask("POST", "/api/link", {"email": email})[0] == 200
        sent = {"token": self.site.newest_link(email), "password": password}
        return self.ask("POST", "/api/password", sent)


@pytest.fixture
def site(tmp_path):
    inbox = []
    site = hosted.Hosted(
        tmp_path / "data",
        "https://example.test",
        lambda *mail: inbox.append(mail),
        admin="Boss@example.com",
        max_users=3,
        ip_header="X-Client",
        read=run_here,
        study=run_here,
    )
    site.inbox = inbox

    def newest_link(email):
        text = next(text for to, _, text in reversed(inbox) if to == email)
        return re.search(r"https://example\.test/#/password\?(\S+)", text)[1]

    site.newest_link = newest_link
    return site


@pytest.fixture
def telemetry(tmp_path):
    write_ibt(tmp_path / "run.ibt", ibt_session(), INFO)
    return (tmp_path / "run.ibt").read_bytes()


def test_joining_signing_out_and_back_in(site):
    ann = Browser(site)
    assert ann.ask("GET", "/api/session")[1] == {"hosted": True, "email": None}
    assert ann.join(" Ann@Example.com ".strip().lower())[0] == 200
    assert ann.ask("GET", "/api/session")[1]["email"] == "ann@example.com"
    old = ann.cookie
    assert ann.ask("POST", "/api/signout")[0] == 200
    ann.cookie = old  # a stolen cookie is worthless after signing out
    assert ann.ask("GET", "/api/files")[0] == 401
    wrong = ann.ask("POST", "/api/signin", {"email": "ann@example.com", "password": "nope"})
    nobody = ann.ask("POST", "/api/signin", {"email": "no@example.com", "password": "nope"})
    assert wrong == nobody and wrong[0] == 403
    assert ann.ask("POST", "/api/signin", {"email": "ANN@example.com", "password": GOOD})[0] == 200
    assert ann.ask("GET", "/api/files")[0] == 200


def test_a_link_works_once_and_ends_other_sessions(site, monkeypatch):
    ann, thief = Browser(site), Browser(site)
    ann.join("ann@example.com")
    thief.cookie = ann.cookie
    assert ann.join("ann@example.com", "a new password")[0] == 200
    assert thief.ask("GET", "/api/files")[0] == 401
    again = {"token": site.newest_link("ann@example.com"), "password": "another one!"}
    assert thief.ask("POST", "/api/password", again)[0] == 400
    assert (
        thief.ask("POST", "/api/signin", {"email": "ann@example.com", "password": GOOD})[0] == 403
    )

    ann.ask("POST", "/api/link", {"email": "ann@example.com"})
    late = {"token": site.newest_link("ann@example.com"), "password": GOOD}
    assert ann.ask("POST", "/api/password", late | {"password": "short"})[0] == 400
    now = time.time()
    monkeypatch.setattr(accounts.time, "time", lambda: now + accounts.LINK_S + 1)
    assert ann.ask("POST", "/api/password", late)[0] == 400
    assert ann.ask("GET", "/api/files")[0] == 200
    monkeypatch.setattr(accounts.time, "time", lambda: now + 2 * accounts.SESSION_S)
    assert ann.ask("GET", "/api/files")[0] == 401


def test_nothing_secret_is_stored(site, tmp_path):
    ann = Browser(site)
    ann.join("ann@example.com")
    ann.ask("POST", "/api/link", {"email": "ann@example.com"})
    stored = (tmp_path / "data" / "accounts.sqlite").read_bytes()
    assert b"ann@example.com" in stored
    for secret in (GOOD, ann.cookie, site.newest_link("ann@example.com")):
        assert secret.encode() not in stored


def test_users_never_see_each_others_files(site, telemetry):
    ann, bob = Browser(site), Browser(site)
    ann.join("ann@example.com")
    bob.join("bob@example.com")
    assert ann.ask("POST", "/api/files?name=run.ibt", telemetry)[0] == 200
    (file,) = ann.ask("GET", "/api/files")[1]["files"]
    assert file["added"] and file["usable"] == 1
    ann.ask("POST", f"/api/result?{CAR}")
    end = time.monotonic() + 30
    while ann.ask("GET", f"/api/result?{CAR}")[1]["state"] != "ready":
        assert time.monotonic() < end
        time.sleep(0.05)

    assert bob.ask("GET", "/api/files")[1]["files"] == []
    assert bob.ask("GET", f"/api/result?{CAR}")[0] == 404
    for name in ("run.ibt", "../../1/added/run.ibt", "..", ""):
        assert bob.ask("POST", "/api/files/remove?" + urlencode({"name": name}))[0] == 404
    assert Browser(site).ask("GET", f"/api/result?{CAR}")[0] == 401

    assert ann.ask("POST", "/api/files/remove?name=run.ibt")[0] == 200
    assert ann.ask("GET", "/api/files")[1]["files"] == []
    kept = [p.name for p in (site.folders / "1").rglob("*") if p.is_file()]
    assert kept == ["files.json"]  # the result went too


def test_only_the_app_can_send_and_only_pages_are_served(site):
    ann = Browser(site)
    ann.join("ann@example.com")
    assert ann.ask("POST", "/api/signout", ours=False)[0] == 403
    assert ann.ask("PUT", "/api/files")[0] == 405
    assert ann.ask("GET", "/")[0] == 200 and ann.ask("GET", "/health") == (200, b"ok")
    for path in ("/../accounts.sqlite", "/accounts.sqlite", "/web/../app.py"):
        assert ann.ask("GET", path)[0] == 404
    for body in (b"", b"[]", b"{", b"[" * 4000, b"x" * 5000):
        assert ann.ask("POST", "/api/signin", body)[0] == 400
    for email in ("a@b", "a b@example.com", "a@example.com\nBcc: b@example.com", None, 3):
        assert ann.ask("POST", "/api/link", {"email": email})[0] == 400


def test_guessing_and_flooding_are_stopped(site):
    ann = Browser(site)
    ann.join("ann@example.com")
    guess = {"email": "ann@example.com", "password": "a wrong guess"}
    found = [
        Browser(site, f"198.51.100.{i}").ask("POST", "/api/signin", guess)[0] for i in range(31)
    ]
    assert found == [403] * 30 + [429]
    asked = [
        Browser(site, f"2001:db8::{i}").ask("POST", "/api/link", {"email": f"u{i}@example.com"})[0]
        for i in range(11)
    ]
    assert asked == [200] * 10 + [429]  # one IPv6 network counts as one place
    other = [Browser(site, f"203.0.113.{i}") for i in range(4)]
    assert [b.ask("POST", "/api/link", {"email": "x@example.com"})[0] for b in other][-1] == 429


def test_room_runs_out_politely(site, telemetry, monkeypatch):
    for i in range(3):
        last = Browser(site)
        last.join(f"u{i}@example.com")
    assert Browser(site).ask("POST", "/api/link", {"email": "late@example.com"})[0] == 200
    assert "full" in site.inbox[-1][1]
    assert last.join("u2@example.com")[0] == 200  # someone with an account still gets a link
    site.space = len(telemetry) // 2
    status, answer = last.ask("POST", "/api/files?name=run.ibt", telemetry)
    assert status == 413 and "space is full" in answer["error"]
    site.space = 1 << 30
    monkeypatch.setattr(hosted, "MAX_FILE", 100)
    assert last.ask("POST", "/api/files?name=run.ibt", telemetry)[0] == 413


def test_leaving_deletes_everything_and_only_the_admin_sees_users(site, telemetry):
    ann, boss = Browser(site), Browser(site)
    ann.join("ann@example.com")
    boss.join("boss@example.com")
    ann.ask("POST", "/api/files?name=run.ibt", telemetry)
    assert ann.ask("GET", "/api/users")[0] == 404
    assert ann.ask("POST", "/api/users/remove", {"id": 2})[0] == 404
    listed = boss.ask("GET", "/api/users")[1]["users"]
    assert [u["email"] for u in listed] == ["ann@example.com", "boss@example.com"]
    assert set(listed[0]) == {"id", "email", "joined", "seen", "used"}
    assert boss.ask("POST", "/api/users/remove", {"id": 2})[0] == 400

    assert ann.ask("POST", "/api/account/remove", {"password": "not it"})[0] == 403
    assert ann.ask("POST", "/api/account/remove", {"password": GOOD})[0] == 200
    assert not (site.folders / "1").exists()
    assert ann.ask("GET", "/api/files")[0] == 401
    ann.join("ann@example.com")  # coming back starts from nothing
    assert ann.ask("GET", "/api/files")[1]["files"] == []
    assert boss.ask("POST", "/api/users/remove", {"id": 3})[0] == 200
    assert ann.ask("GET", "/api/files")[0] == 401


def test_a_failed_email_is_admitted(site):
    def fail(*_):
        raise OSError("no route")

    site.send = fail
    assert Browser(site).ask("POST", "/api/link", {"email": "ann@example.com"})[0] == 503


def count_to(n, progress):
    for i in range(n):
        progress(i)
    return n


def hang():
    time.sleep(60)


def crash():
    raise RecursionError


def test_work_on_files_runs_apart():
    steps = []
    apart = Apart(20)
    assert apart(count_to, 3, progress=steps.append) == 3 and steps == [0, 1, 2]
    with pytest.raises(ValueError, match="could not be handled"):
        apart(crash)
    apart.seconds = 0.5
    with pytest.raises(ValueError, match="too much time"):
        apart(hang)
