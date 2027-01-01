"""The daybreak poll as a job: registered only when configured, quiet when daybreak is
down, and a pull that stored something brings the recompute forward."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx

from app.db import open_db
from app.ingest import daybreak
from app.jobs import scheduler as jobs
from app.metrics.job import RECOMPUTE_JOB
from tests.ingest.test_daybreak import ORIGIN, TOKEN, body, entry


def configured(settings):
    return replace(settings, daybreak_url=ORIGIN, daybreak_read_token=TOKEN)


def build(settings, now=None):
    return jobs.build_scheduler(settings, lambda: open_db(settings.storage.db_path), now)


def test_the_job_is_registered_only_with_both_the_origin_and_the_token(jobs_settings):
    for partial in (
        jobs_settings,
        replace(jobs_settings, daybreak_url=ORIGIN),
        replace(jobs_settings, daybreak_read_token=TOKEN),
    ):
        assert {job.id for job in build(partial).get_jobs()} == jobs.CORE_JOBS
    now = datetime(2026, 12, 23, 15, tzinfo=UTC)
    built = build(configured(jobs_settings), now)
    by_id = {job.id: job for job in built.get_jobs()}
    assert set(by_id) == jobs.CORE_JOBS | {jobs.DAYBREAK_JOB, jobs.REFRESH_JOB}
    job = by_id[jobs.DAYBREAK_JOB]
    assert job.trigger.interval == timedelta(minutes=jobs_settings.daybreak.poll_minutes)
    assert job.next_run_time == now + jobs.DAYBREAK_FIRST_DELAY
    assert jobs.DAYBREAK_JOB in built.job_stats


def fake_fetch(monkeypatch, content: bytes | Exception) -> None:
    def fetch(base, token, first_day, last_day, client=None) -> bytes:
        if isinstance(content, Exception):
            raise content
        return content

    monkeypatch.setattr(daybreak, "fetch_sessions", fetch)


def test_a_pull_that_stored_sessions_brings_the_recompute_forward(db, jobs_settings, monkeypatch):
    settings = configured(jobs_settings)
    built = build(settings)
    built.start(paused=True)
    try:
        later = built.get_job(RECOMPUTE_JOB).next_run_time
        fake_fetch(monkeypatch, body([entry("2026-12-22")], "2026-01-01", "2030-01-01"))
        built.get_job(jobs.DAYBREAK_JOB).func()
        moved = built.get_job(RECOMPUTE_JOB).next_run_time
        assert moved < later
        assert db.execute("SELECT COUNT(*) FROM daybreak_sessions").fetchone()[0] == 1

        built.get_job(RECOMPUTE_JOB).modify(next_run_time=later)
        built.get_job(jobs.DAYBREAK_JOB).func()
        assert built.get_job(RECOMPUTE_JOB).next_run_time == later, "a duplicate moves nothing"
    finally:
        built.shutdown(wait=False)


def test_daybreak_being_down_is_counted_quietly_and_changes_nothing(
    db, jobs_settings, monkeypatch, caplog
):
    settings = configured(jobs_settings)
    built = build(settings)
    fake_fetch(monkeypatch, body([entry("2026-12-22")], "2026-01-01", "2030-01-01"))
    built.get_job(jobs.DAYBREAK_JOB).func()
    fake_fetch(monkeypatch, httpx.ConnectError("no route to host"))
    built.get_job(jobs.DAYBREAK_JOB).func()
    built.get_job(jobs.DAYBREAK_JOB).func()
    stats = built.job_stats[jobs.DAYBREAK_JOB]
    assert (stats.runs, stats.failures) == (3, 2)
    assert "Traceback" not in caplog.text
    assert db.execute("SELECT COUNT(*) FROM daybreak_sessions").fetchone()[0] == 1


def test_the_daily_refresh_recomputes_whatever_the_pull_did(db, jobs_settings, monkeypatch):
    settings = configured(jobs_settings)
    built = build(settings)
    job = built.get_job(jobs.REFRESH_JOB)
    assert str(job.trigger) == "cron[hour='7', minute='30']"
    assert str(job.trigger.timezone) == "America/New_York"
    assert job.misfire_grace_time == jobs.REFRESH_MISFIRE_GRACE_S
    built.start(paused=True)
    try:
        later = built.get_job(RECOMPUTE_JOB).next_run_time
        payload = body([entry("2026-12-22")], "2026-01-01", "2030-01-01")
        for content in (payload, payload, httpx.ConnectError("no route to host")):
            built.get_job(RECOMPUTE_JOB).modify(next_run_time=later)
            fake_fetch(monkeypatch, content)
            job.func()
            assert built.get_job(RECOMPUTE_JOB).next_run_time < later, repr(content)
        assert db.execute("SELECT COUNT(*) FROM daybreak_sessions").fetchone()[0] == 1
        stats = built.job_stats[jobs.REFRESH_JOB]
        assert (stats.runs, stats.failures) == (3, 1)
    finally:
        built.shutdown(wait=False)
