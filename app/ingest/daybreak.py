"""Daybreak sessions poller: the days Max's workout app recorded as done.

Daybreak (a separate app of Max's, hosted off the LAN) plans and logs his workouts. Its
one read-only route, `GET /api/sessions?from=YYYY-MM-DD&to=YYYY-MM-DD`, answers with the
day, kind, done flag and finish time of every session in the range and nothing else. This
module fetches that range, archives the response verbatim as
`data/raw/daybreak/<utc stamp>_<sha8>.json`, and replaces the stored rows of the range with
what the response holds, so a day reopened or removed in daybreak follows on the next pull.
The latest response's bytes again are a no-op; an earlier response's bytes coming back are
applied again as the newest (`_move_to_end`). The metrics engine reads `daybreak_sessions`
and credits a done day's quality workout (notes.txt § Goal model, Daybreak credit).

Egress. The request goes to the one configured origin (DAYBREAK_URL in .env) over https
(plain http only to a loopback host, for a local run), carries the two dates and the bearer
token (DAYBREAK_READ_TOKEN), and nothing about Max's health. Redirects are refused whatever
their target, so the token never follows one.

Daybreak's dates are America/New_York local days, the same boundary as here; a date is
stored as written.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from app.config import DAYBREAK_MAX_WINDOW_DAYS, Settings
from app.ingest.health import archive_raw, run_ingest
from app.timeutil import local_day, now_utc, to_utc_iso

SOURCE = "daybreak"
SESSIONS_PATH = "/api/sessions"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
TIMEOUT_S = 30.0
MAX_BYTES = 4 * 1024 * 1024
MAX_SPAN_DAYS = DAYBREAK_MAX_WINDOW_DAYS
MIN_TOKEN_LEN = 32
REST_KIND = "rest"
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KIND = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class DaybreakError(RuntimeError):
    """The sessions route could not be fetched from the configured origin as required."""


@dataclass(frozen=True)
class Session:
    day_local: str
    kind: str
    done: bool
    ended_at_utc: str | None

    @property
    def credits(self) -> bool:
        """A finished session that was a workout; a rest day is never a credit."""
        return self.done and self.kind != REST_KIND


@dataclass(frozen=True)
class Pull:
    first_day: str
    last_day: str
    sessions: tuple[Session, ...]


@dataclass(frozen=True)
class PollResult:
    status: str
    raw_archive_id: int | None = None
    sessions: int = 0


def sessions_url(base: str) -> httpx.URL:
    """The route's URL on the configured origin. DaybreakError unless the origin is https,
    or http on a loopback host, with no credentials, query or path of its own."""
    try:
        origin = httpx.URL(base)
    except httpx.InvalidURL as exc:
        raise DaybreakError(f"DAYBREAK_URL is not a URL: {exc}") from exc
    secure = origin.scheme == "https" or (origin.scheme == "http" and origin.host in LOOPBACK_HOSTS)
    if not secure or not origin.host:
        raise DaybreakError(f"refusing {origin.scheme}://{origin.host}: DAYBREAK_URL must be https")
    if origin.userinfo or origin.query or origin.path not in ("", "/"):
        raise DaybreakError("DAYBREAK_URL must be an origin only: scheme and host, no path")
    return origin.copy_with(path=SESSIONS_PATH)


def _day(text: object, name: str) -> str:
    if not isinstance(text, str) or not _DAY.match(text):
        raise ValueError(f"{name} is not a YYYY-MM-DD date: {text!r}")
    return date.fromisoformat(text).isoformat()


def _same_range(body: bytes, first_day: str, last_day: str) -> None:
    """DaybreakError when the answer names a range other than the one asked for: a stored
    range is replaced by its answer, so an answer for a wider one must never be applied. A
    body that names no range at all is left for the parser to refuse once archived."""
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return
    if not isinstance(payload, dict) or "from" not in payload or "to" not in payload:
        return
    if (payload["from"], payload["to"]) != (first_day, last_day):
        raise DaybreakError(
            f"asked for {first_day}..{last_day}, answered {payload['from']!r}..{payload['to']!r}"
        )


def fetch_sessions(
    base: str, token: str, first_day: str, last_day: str, client: httpx.Client | None = None
) -> bytes:
    """GET the range. The only outbound call this module makes.

    Raises DaybreakError for a refused origin, a short token, a redirect, an oversized
    body or an answer for another range, and httpx.HTTPError for transport and status failures.
    """
    url = sessions_url(base)
    if len(token) < MIN_TOKEN_LEN:
        raise DaybreakError(f"DAYBREAK_READ_TOKEN is under {MIN_TOKEN_LEN} characters")
    params = {"from": _day(first_day, "from"), "to": _day(last_day, "to")}
    own = client is None
    session = client or httpx.Client(timeout=TIMEOUT_S, trust_env=False)
    try:
        request = session.build_request(
            "GET", url, params=params, headers={"authorization": f"Bearer {token}"}
        )
        response = session.send(request, follow_redirects=False)
        try:
            if response.is_redirect or response.next_request is not None:
                raise DaybreakError(
                    f"refusing redirect {response.status_code}; "
                    "the route must answer from the configured origin"
                )
            response.raise_for_status()
            if len(response.content) > MAX_BYTES:
                raise DaybreakError(
                    f"response is {len(response.content)} bytes, over the {MAX_BYTES} cap"
                )
            _same_range(response.content, params["from"], params["to"])
            return response.content
        finally:
            response.close()
    finally:
        if own:
            session.close()


def _ended_at(value: object, day: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"endedAt of {day} is not a string")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"endedAt of {day} is not an ISO instant: {value!r}") from exc
    if moment.tzinfo is None:
        raise ValueError(f"endedAt of {day} has no offset: {value!r}")
    return to_utc_iso(moment)


def parse_sessions(body: bytes) -> Pull:
    """The response as a Pull; ValueError for anything that is not the route's shape.
    Fields the route does not promise are ignored and never stored."""
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"malformed json: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise ValueError("not a sessions response: ok is not true")
    first_day, last_day = _day(payload.get("from"), "from"), _day(payload.get("to"), "to")
    if first_day > last_day:
        raise ValueError(f"from {first_day} is after to {last_day}")
    entries = payload.get("sessions")
    if not isinstance(entries, list):
        raise ValueError("sessions is not a list")
    sessions: dict[str, Session] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("a session is not an object")
        day = _day(entry.get("date"), "date")
        if not first_day <= day <= last_day:
            raise ValueError(f"session {day} is outside {first_day}..{last_day}")
        if day in sessions:
            raise ValueError(f"session {day} appears twice")
        kind, done = entry.get("kind"), entry.get("done")
        if not isinstance(kind, str) or not _KIND.match(kind):
            raise ValueError(f"kind of {day} is not a plain word: {kind!r}")
        if not isinstance(done, bool):
            raise ValueError(f"done of {day} is not true or false")
        sessions[day] = Session(day, kind, done, _ended_at(entry.get("endedAt"), day))
    return Pull(first_day, last_day, tuple(sessions[day] for day in sorted(sessions)))


def store_pull(conn: sqlite3.Connection, pull: Pull) -> int:
    """Replace the stored rows of the pull's range with its sessions."""
    conn.execute(
        "DELETE FROM daybreak_sessions WHERE day_local >= ? AND day_local <= ?",
        (pull.first_day, pull.last_day),
    )
    conn.executemany(
        "INSERT INTO daybreak_sessions (day_local, kind, done, ended_at_utc) VALUES (?, ?, ?, ?)",
        [(s.day_local, s.kind, int(s.done), s.ended_at_utc) for s in pull.sessions],
    )
    return len(pull.sessions)


def apply_sessions(
    conn: sqlite3.Connection, body: bytes, raw_archive_id: int, settings: Settings, first: bool
) -> int:
    """Parse and store one response inside the caller's transaction."""
    return store_pull(conn, parse_sessions(body))


def ingest_archived(
    conn: sqlite3.Connection,
    body: bytes,
    raw_archive_id: int,
    settings: Settings,
    raw_dir: Path | None = None,
) -> int:
    """Parse and store an already-archived response, keeping raw_archive.id order."""
    stored, _ = run_ingest(conn, body, raw_archive_id, settings, apply_sessions, raw_dir)
    assert isinstance(stored, int)
    return stored


def window(settings: Settings, now: datetime | None = None, since: str | None = None) -> tuple:
    """(first day, last day) of a pull: `since`, or `window_days` back, through today in
    the home timezone."""
    today = date.fromisoformat(local_day(now or now_utc(), settings.home_tz))
    first = (
        date.fromisoformat(_day(since, "since"))
        if since is not None
        else today - timedelta(days=settings.daybreak.window_days)
    )
    if first > today:
        raise ValueError(f"{first} is after today ({today})")
    if (today - first).days > MAX_SPAN_DAYS:
        raise ValueError(f"{first} is more than {MAX_SPAN_DAYS} days back; the route refuses it")
    return first.isoformat(), today.isoformat()


def configured(settings: Settings) -> bool:
    return bool(settings.daybreak_url and settings.daybreak_read_token)


def read_sessions(conn: sqlite3.Connection) -> list[Session]:
    """Every stored session, newest day first."""
    return [
        Session(row["day_local"], row["kind"], bool(row["done"]), row["ended_at_utc"])
        for row in conn.execute(
            "SELECT day_local, kind, done, ended_at_utc FROM daybreak_sessions "
            "ORDER BY day_local DESC"
        )
    ]


def _latest_applied(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        "SELECT MAX(id) FROM raw_archive WHERE source = ? AND parsed_ok = 1", (SOURCE,)
    ).fetchone()
    return None if row[0] is None else int(row[0])


def _move_to_end(conn: sqlite3.Connection, raw_archive_id: int, moment: datetime) -> int:
    """Give an archived response a new, highest raw_archive id and this receipt time.

    The same bytes come back when daybreak returns to an earlier state (a day marked done
    and then reopened). The stored rows hold a later response by then, so these bytes have
    to be applied again, and replay, which applies in id order, has to end on them too. The
    file on disk is the same one. The row is left unparsed for the ingest that follows.
    The same holds for bytes archived before a later response but never parsed (a kill
    between the archive and the ingest): fetched again now, they are the newest.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT source, sha256, path, byte_len FROM raw_archive WHERE id = ?",
            (raw_archive_id,),
        ).fetchone()
        conn.execute("DELETE FROM raw_archive WHERE id = ?", (raw_archive_id,))
        cursor = conn.execute(
            "INSERT INTO raw_archive (source, received_at_utc, sha256, path, byte_len, parsed_ok) "
            "VALUES (?, ?, ?, ?, ?, 0)",
            (row["source"], to_utc_iso(moment), row["sha256"], row["path"], row["byte_len"]),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return int(cursor.lastrowid)


def poll_daybreak(
    conn: sqlite3.Connection,
    settings: Settings,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    since: str | None = None,
) -> PollResult:
    """Fetch the window, archive it, store its sessions. The bytes last applied are a no-op.

    Fetch failures (DaybreakError, httpx.HTTPError) propagate: nothing was archived. A
    response that archived but is not the route's shape is marked in raw_archive and
    changes no row.
    """
    if not configured(settings):
        return PollResult("unconfigured")
    first_day, last_day = window(settings, now, since)
    body = fetch_sessions(
        settings.daybreak_url, settings.daybreak_read_token, first_day, last_day, client
    )
    archived = archive_raw(conn, settings.storage.raw_dir, body, source=SOURCE, received_at=now)
    raw_archive_id = archived.raw_archive_id
    latest = _latest_applied(conn)
    if archived.duplicate and raw_archive_id == latest:
        return PollResult("duplicate", raw_archive_id)
    if latest is not None and raw_archive_id < latest:
        raw_archive_id = _move_to_end(conn, raw_archive_id, now or now_utc())
    try:
        stored = ingest_archived(conn, body, raw_archive_id, settings)
    except ValueError:
        return PollResult("malformed", raw_archive_id)
    return PollResult("ok", raw_archive_id, stored)
