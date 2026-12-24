"""Daybreak's sessions route as a source: what is asked, what is refused, what is stored,
and that a pull is idempotent and replayable (app/ingest/daybreak.py)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest

from app.ingest import daybreak
from app.ingest.daybreak import DaybreakError, Session, parse_sessions, poll_daybreak
from tests.conftest import count
from tools import replay

ORIGIN = "https://daybreak.example.test"
TOKEN = "t" * 40
NOW = datetime(2026, 12, 23, 15, tzinfo=UTC)


def body(sessions: list[dict], first: str = "2026-11-18", last: str = "2026-12-23") -> bytes:
    return json.dumps({"ok": True, "from": first, "to": last, "sessions": sessions}).encode()


def entry(day: str, kind: str = "strength", done: bool = True, ended: str | None = "") -> dict:
    ended_at = f"{day}T11:58:03.000Z" if ended == "" else ended
    return {"date": day, "kind": kind, "done": done, "endedAt": ended_at}


class Route:
    def __init__(self, content: bytes, status: int = 200, headers: dict | None = None):
        self.content, self.status, self.headers = content, status, headers or {}
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, content=self.content, headers=self.headers)

    def client(self, **kwargs) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle), **kwargs)


@pytest.fixture
def db_settings(settings):
    return replace(settings, daybreak_url=ORIGIN, daybreak_read_token=TOKEN)


def stored(db) -> list[tuple]:
    return [
        tuple(row)
        for row in db.execute(
            "SELECT day_local, kind, done, ended_at_utc FROM daybreak_sessions ORDER BY day_local"
        )
    ]


def poll(db, settings, sessions: list[dict], now: datetime = NOW) -> daybreak.PollResult:
    return poll_daybreak(db, settings, Route(body(sessions)).client(), now)


def test_parse_keeps_the_four_fields_and_normalises_the_finish_time():
    pull = parse_sessions(
        body(
            [
                {**entry("2026-12-22"), "notes": "felt strong", "sets": [{"weightLb": 30}]},
                entry("2026-12-21", "run", False, None),
                entry("2026-12-20", "rest", True, "2026-12-20T09:00:00-05:00"),
            ]
        )
    )
    assert (pull.first_day, pull.last_day) == ("2026-11-18", "2026-12-23")
    assert pull.sessions == (
        Session("2026-12-20", "rest", True, "2026-12-20T14:00:00Z"),
        Session("2026-12-21", "run", False, None),
        Session("2026-12-22", "strength", True, "2026-12-22T11:58:03Z"),
    )
    assert [s.credits for s in pull.sessions] == [False, False, True]


@pytest.mark.parametrize(
    "raw",
    [
        b"<html>login</html>",
        b"[]",
        json.dumps({"ok": False, "error": "unauthorized"}).encode(),
        json.dumps({"ok": True, "from": "2026-12-01", "to": "2026-12-23"}).encode(),
        body([], first="2026-12-24", last="2026-12-23"),
        body([], first="12/01/2026"),
        body([entry("2026-11-17")]),
        body([entry("2026-12-22"), entry("2026-12-22")]),
        body([entry("2026-02-30")], first="2026-01-01"),
        body([{**entry("2026-12-22"), "kind": "Strength; DROP"}]),
        body([{**entry("2026-12-22"), "done": "yes"}]),
        body([{**entry("2026-12-22"), "done": 1}]),
        body([entry("2026-12-22", ended="yesterday")]),
        body([entry("2026-12-22", ended="2026-12-22T11:58:03")]),
        body(["2026-12-22"]),
    ],
)
def test_anything_that_is_not_the_routes_shape_is_refused(raw):
    with pytest.raises(ValueError):
        parse_sessions(raw)


def test_the_request_carries_two_dates_and_the_token_and_nothing_else(db, db_settings):
    route = Route(body([]))
    poll_daybreak(db, db_settings, route.client(), NOW)
    (request,) = route.requests
    assert request.method == "GET" and request.content == b""
    assert str(request.url) == f"{ORIGIN}/api/sessions?from=2026-11-18&to=2026-12-23"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert "cookie" not in request.headers


@pytest.mark.parametrize(
    "url",
    [
        "http://daybreak.example.test",
        "http://192.168.1.5:3000",
        "ftp://daybreak.example.test",
        "https://user:pw@daybreak.example.test",
        "https://daybreak.example.test/api/other",
        "https://daybreak.example.test/?x=1",
        "daybreak.example.test",
        "https://",
    ],
)
def test_only_an_https_origin_is_ever_asked(db, db_settings, url):
    route = Route(body([]))
    with pytest.raises(DaybreakError):
        poll_daybreak(db, replace(db_settings, daybreak_url=url), route.client(), NOW)
    assert route.requests == [] and count(db, "raw_archive") == 0


def test_a_loopback_origin_may_be_plain_http(db, db_settings):
    route = Route(body([entry("2026-12-22")]))
    local = replace(db_settings, daybreak_url="http://127.0.0.1:3111")
    assert poll_daybreak(db, local, route.client(), NOW).status == "ok"
    assert route.requests[0].url.host == "127.0.0.1"


def test_a_short_token_is_never_sent(db, db_settings):
    route = Route(body([]))
    with pytest.raises(DaybreakError, match="under 32"):
        poll_daybreak(db, replace(db_settings, daybreak_read_token="short"), route.client(), NOW)
    assert route.requests == []


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_refused_and_the_token_does_not_follow(db, db_settings, status):
    route = Route(b"", status, {"location": "https://elsewhere.example.test/api/sessions"})
    with pytest.raises(DaybreakError, match="redirect"):
        poll_daybreak(db, db_settings, route.client(follow_redirects=True), NOW)
    assert [r.url.host for r in route.requests] == ["daybreak.example.test"]
    assert count(db, "raw_archive") == 0


@pytest.mark.parametrize("status", [401, 400, 503])
def test_an_error_status_archives_nothing(db, db_settings, status):
    route = Route(json.dumps({"ok": False, "error": "unauthorized"}).encode(), status)
    with pytest.raises(httpx.HTTPStatusError):
        poll_daybreak(db, db_settings, route.client(), NOW)
    assert count(db, "raw_archive") == 0 and stored(db) == []


def test_an_oversized_body_is_refused(db, db_settings, monkeypatch):
    monkeypatch.setattr(daybreak, "MAX_BYTES", 10)
    with pytest.raises(DaybreakError, match="over the 10 cap"):
        poll(db, db_settings, [])
    assert count(db, "raw_archive") == 0


def test_unconfigured_polls_nothing(db, settings, db_settings):
    route = Route(body([]))
    for partial in (
        settings,
        replace(db_settings, daybreak_url=""),
        replace(db_settings, daybreak_read_token=""),
    ):
        assert poll_daybreak(db, partial, route.client(), NOW).status == "unconfigured"
    assert route.requests == []


def test_a_pull_archives_raw_first_and_the_same_pull_again_changes_nothing(db, db_settings):
    sessions = [entry("2026-12-21", "run"), entry("2026-12-22")]
    first = poll(db, db_settings, sessions)
    assert (first.status, first.sessions) == ("ok", 2)
    row = db.execute("SELECT source, path, parsed_ok FROM raw_archive").fetchone()
    assert (row["source"], row["parsed_ok"]) == ("daybreak", 1)
    archived = db_settings.storage.raw_dir / row["path"]
    assert archived.read_bytes() == body(sessions)
    before = stored(db)
    assert before == [
        ("2026-12-21", "run", 1, "2026-12-21T11:58:03Z"),
        ("2026-12-22", "strength", 1, "2026-12-22T11:58:03Z"),
    ]
    assert poll(db, db_settings, sessions).status == "duplicate"
    assert stored(db) == before and count(db, "raw_archive") == 1


def test_a_pull_replaces_its_range_and_leaves_days_outside_it(db, db_settings):
    db.execute("INSERT INTO daybreak_sessions VALUES ('2026-10-01', 'run', 1, NULL)")
    poll(db, db_settings, [entry("2026-12-21", "run"), entry("2026-12-22")])
    poll(db, db_settings, [entry("2026-12-22", done=False, ended=None)])
    assert stored(db) == [
        ("2026-10-01", "run", 1, None),
        ("2026-12-22", "strength", 0, None),
    ]


def test_a_malformed_response_is_archived_flagged_and_changes_no_row(db, db_settings):
    poll(db, db_settings, [entry("2026-12-22")])
    before = stored(db)
    route = Route(b'{"ok": true, "sessions": "soon"}')
    result = poll_daybreak(db, db_settings, route.client(), NOW)
    assert result.status == "malformed"
    flagged = db.execute(
        "SELECT parsed_ok, error FROM raw_archive WHERE id = ?", (result.raw_archive_id,)
    ).fetchone()
    assert flagged["parsed_ok"] == 0 and "ValueError" in flagged["error"]
    assert stored(db) == before


def replayed(db, settings, tmp_path) -> list[tuple]:
    scratch = replay.replay(settings.storage.raw_dir, tmp_path / "scratch.db", settings, None, db)
    try:
        return stored(scratch)
    finally:
        scratch.close()


def test_bytes_that_return_to_an_earlier_state_are_applied_again_and_replay_agrees(
    db, db_settings, tmp_path
):
    """Done, then reopened: the reopened response is byte for byte the one before the day
    was done. It must win, in the live table and in a replay of the archive."""
    open_day = [entry("2026-12-22", done=False, ended=None)]
    done_day = [entry("2026-12-22")]
    assert poll(db, db_settings, open_day).status == "ok"
    assert poll(db, db_settings, done_day).status == "ok"
    assert stored(db) == [("2026-12-22", "strength", 1, "2026-12-22T11:58:03Z")]

    again = poll(db, db_settings, open_day, NOW.replace(hour=16))
    assert again.status == "ok"
    assert stored(db) == [("2026-12-22", "strength", 0, None)]
    rows = db.execute(
        "SELECT id, received_at_utc, parsed_ok FROM raw_archive ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (2, "2026-12-23T15:00:00Z", 1),
        (3, "2026-12-23T16:00:00Z", 1),
    ]
    assert again.raw_archive_id == max(r["id"] for r in rows)
    assert len(list((db_settings.storage.raw_dir / "daybreak").glob("*.json"))) == 2
    assert replayed(db, db_settings, tmp_path) == stored(db)

    assert poll(db, db_settings, open_day).status == "duplicate"
    assert poll(db, db_settings, done_day).status == "ok"
    assert replayed(db, db_settings, tmp_path) == stored(db)
    assert stored(db)[0][2] == 1


def test_replay_of_the_archive_reproduces_live(db, db_settings, tmp_path):
    poll(db, db_settings, [entry("2026-12-21", "run")])
    poll(db, db_settings, [entry("2026-12-21", "run"), entry("2026-12-22")])
    poll(db, db_settings, [entry("2026-12-22", "class")])
    assert replayed(db, db_settings, tmp_path) == stored(db)
    assert "daybreak_sessions" in replay.DATA_TABLES
    assert replay.INGESTERS["daybreak"] is daybreak.ingest_archived


def test_the_window_is_the_configured_days_through_today_in_the_home_timezone(db_settings):
    late = datetime(2026, 12, 24, 3, tzinfo=UTC)
    assert daybreak.window(db_settings, late) == ("2026-11-18", "2026-12-23")
    assert daybreak.window(db_settings, NOW, "2026-12-07") == ("2026-12-07", "2026-12-23")
    with pytest.raises(ValueError, match="after today"):
        daybreak.window(db_settings, NOW, "2026-12-24")
    with pytest.raises(ValueError, match="400 days"):
        daybreak.window(db_settings, NOW, "2025-01-01")


def test_bytes_archived_but_never_parsed_are_the_newest_when_fetched_again(db, db_settings):
    """A kill between the archive and the ingest leaves the done response unparsed. The day
    is then reopened and pulled, and done again: the done bytes must win at once."""
    done_day = [entry("2026-12-22")]
    daybreak.archive_raw(
        db, db_settings.storage.raw_dir, body(done_day), source=daybreak.SOURCE, received_at=NOW
    )
    assert poll(db, db_settings, [entry("2026-12-22", done=False, ended=None)]).status == "ok"
    again = poll(db, db_settings, done_day)
    assert again.status == "ok" and again.raw_archive_id == 3
    assert stored(db) == [("2026-12-22", "strength", 1, "2026-12-22T11:58:03Z")]
    assert [r["id"] for r in db.execute("SELECT id FROM raw_archive ORDER BY id")] == [2, 3]


def test_a_window_the_route_would_refuse_is_refused_at_load(monkeypatch):
    from app import config

    assert config._daybreak_window(400) == 400
    with pytest.raises(ValueError, match="at most 400"):
        config._daybreak_window(401)
    assert daybreak.MAX_SPAN_DAYS == config.DAYBREAK_MAX_WINDOW_DAYS


def test_an_answer_for_another_range_is_refused_and_clears_nothing(db, db_settings):
    poll(db, db_settings, [entry("2026-12-22")])
    before = stored(db)
    wide = Route(body([], first="2026-01-01", last="2026-12-31"))
    with pytest.raises(DaybreakError, match="asked for 2026-11-18..2026-12-23"):
        poll_daybreak(db, db_settings, wide.client(), NOW)
    assert stored(db) == before and count(db, "raw_archive") == 1
