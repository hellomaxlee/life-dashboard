"""`tools.sync --source daybreak`, `tools.workout --list`, the /workouts page and
`tools.replay --verify` with daybreak sessions stored."""

from __future__ import annotations

import json

import httpx

from app.ingest import daybreak
from app.metrics.engine import recompute
from app.timeutil import local_day, now_utc
from tests.ingest.test_daybreak import ORIGIN, TOKEN, body, entry
from tools import replay, sync, workout


def configure(monkeypatch) -> None:
    monkeypatch.setenv("DAYBREAK_URL", ORIGIN)
    monkeypatch.setenv("DAYBREAK_READ_TOKEN", TOKEN)


def fake_fetch(monkeypatch, sessions: list[dict] | Exception, calls: list | None = None) -> None:
    def fetch(base, token, first_day, last_day, client=None) -> bytes:
        if calls is not None:
            calls.append((base, first_day, last_day))
        if isinstance(sessions, Exception):
            raise sessions
        return body(sessions, first_day, last_day)

    monkeypatch.setattr(daybreak, "fetch_sessions", fetch)


def day_row(db, day: str) -> dict:
    row = db.execute(
        "SELECT metrics_json FROM daily_metrics WHERE day_local = ?", (day,)
    ).fetchone()
    return json.loads(row["metrics_json"])


def test_sync_says_clearly_when_unconfigured(settings, capsys, monkeypatch):
    assert sync.main(["--source", "daybreak"]) == 2
    assert "DAYBREAK_URL or DAYBREAK_READ_TOKEN is not set" in capsys.readouterr().err
    monkeypatch.setenv("DAYBREAK_URL", ORIGIN)
    assert sync.main(["--source", "daybreak"]) == 2


def test_sync_pulls_stores_and_recomputes(db, settings, monkeypatch, capsys):
    configure(monkeypatch)
    today = local_day(now_utc(), settings.home_tz)
    calls: list = []
    fake_fetch(monkeypatch, [entry(today, "run")], calls)
    assert sync.main(["--source", "daybreak"]) == 0
    assert capsys.readouterr().out.strip() == "daybreak ok raw_archive_id=1 sessions=1"
    row = day_row(db, today)
    assert row["quality_workout"] is True and row["daybreak_kind"] == "run"
    assert calls[0][0] == ORIGIN and calls[0][2] == today

    assert sync.main(["--source", "daybreak"]) == 0
    assert capsys.readouterr().out.strip() == "daybreak duplicate raw_archive_id=1"

    assert sync.main(["--source", "daybreak", "--since", today]) == 0
    assert calls[-1][1:] == (today, today)

    capsys.readouterr()
    monkeypatch.setattr(daybreak, "fetch_sessions", lambda *a, **k: b'{"ok": true}')
    assert sync.main(["--source", "daybreak"]) == 1
    assert capsys.readouterr().out.strip() == "daybreak malformed raw_archive_id=3"

    fake_fetch(monkeypatch, httpx.ConnectError("no route to host"))
    assert sync.main(["--source", "daybreak"]) == 1
    assert "daybreak fetch failed: ConnectError" in capsys.readouterr().err
    assert sync.main(["--source", "daybreak", "--since", "2020-01-01"]) == 1
    assert "400 days" in capsys.readouterr().err


def test_workout_list_and_the_page_show_daybreak_days(client, db, settings, monkeypatch, capsys):
    configure(monkeypatch)
    today = local_day(now_utc(), settings.home_tz)
    fake_fetch(monkeypatch, [{**entry(today, "hiit"), "notes": "<b>secret</b>"}])
    assert sync.main(["--source", "daybreak"]) == 0
    capsys.readouterr()

    assert workout.main(["--list"]) == 0
    assert f"{today}  daybreak hiit  done {today}T11:58:03Z" in capsys.readouterr().out

    page = client.get("/workouts").text
    assert "<h2>From daybreak</h2>" in page
    assert f"<td>{today}</td><td>hiit</td><td>done</td><td>yes</td>" in page
    assert "secret" not in page
    assert "No daybreak sessions." not in page


def test_the_page_says_so_with_no_sessions(client):
    assert "No daybreak sessions." in client.get("/workouts").text


def test_verify_stays_green_with_daybreak_sessions(db, settings, monkeypatch, tmp_path, capsys):
    configure(monkeypatch)
    today = local_day(now_utc(), settings.home_tz)
    fake_fetch(monkeypatch, [entry(today, done=False, ended=None)])
    assert sync.main(["--source", "daybreak"]) == 0
    fake_fetch(monkeypatch, [entry(today)])
    assert sync.main(["--source", "daybreak"]) == 0
    fake_fetch(monkeypatch, [entry(today, done=False, ended=None)])
    assert sync.main(["--source", "daybreak"]) == 0
    assert day_row(db, today)["quality_workout"] is False
    fake_fetch(monkeypatch, [entry(today)])
    assert sync.main(["--source", "daybreak"]) == 0
    recompute(db, settings)
    assert day_row(db, today)["quality_workout"] is True
    capsys.readouterr()

    assert replay.main(["--verify", "--scratch", str(tmp_path / "verify.db")]) == 0, (
        capsys.readouterr().out
    )


def test_an_empty_daybreak_table_leaves_the_snapshot_and_checksum_as_they_were(db):
    """A backup taken before migration 012 recorded a checksum with no such table in it."""
    before = replay.snapshot(db)
    assert "daybreak_sessions" not in before
    db.execute("INSERT INTO daybreak_sessions VALUES ('2026-12-22', 'run', 1, NULL)")
    after = replay.snapshot(db)
    assert [row["day_local"] for row in after["daybreak_sessions"]] == ["2026-12-22"]
    assert replay.checksum(after) != replay.checksum(before)
    db.execute("DELETE FROM daybreak_sessions")
    assert replay.checksum(replay.snapshot(db)) == replay.checksum(before)
