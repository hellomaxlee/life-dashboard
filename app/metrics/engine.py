"""Recompute every daily and weekly metrics row from the stored tables.

`recompute` is the one function that touches the database. It reads active (not withdrawn)
activities and their HR series through `app.ingest.activities`, and
sleep, steps, wellness, books, health pushes and the load-bar history, computes every row
from the first stored day through today, and writes the changed rows and any new
calibration in one `BEGIN IMMEDIATE` transaction. It rewrites only the keys in
`keys.DAILY_KEYS` / `keys.WEEKLY_KEYS`; whatever else a row holds (ingest's Claude usage,
the summary's line) is kept. Run twice on the same data and clock it changes nothing.

A workout belongs to the home-timezone day its start falls on, and to that day's week.

A manual override (`manual_workouts`, app/metrics/manual.py) credits its day with one quality
workout when no scored activity already earned it: `quality_workout` true, `workout_count` at
least 1, `manual_workout` true, and one entry in the week's count timed at the override's
recorded moment. It carries no load figure (`workout_load` stays what the scored activities
say) but, on a day with no scored activity at all, the week's load bar stands in as the day's
TRIMP so the acute/chronic balance does not read the day as rest. A day that already has a
scored quality workout is unchanged by an override except for the two manual keys. A day
whose row still says `manual_workout` after its override was removed is recomputed once more
even when it lies before the first stored sample, so the credit does not linger.

A daybreak credit (`daybreak_sessions`, app/ingest/daybreak.py) works the same way for a day
daybreak recorded as done and not as rest: `daybreak_workout` true with its `daybreak_kind`,
the dot when no scored activity earned it, one entry in the week's count timed at the
session's finish (the end of the day when daybreak gave none), and the bar as the day's
TRIMP only when no activity was scored. A day holding both an override and a daybreak
session is one dot, timed by the override. A judged credit counts only on a day with none
of the three.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.ingest.activities import HrSampleRow, active_activities_sql, active_hr_samples
from app.ingest.daybreak import Session as DaybreakSession
from app.ingest.daybreak import read_sessions
from app.ingest.health import SOURCE as HEALTH_SOURCE
from app.metrics import books as books_rules
from app.metrics.bandwidth import NightSignal, bandwidth_json, night_signals
from app.metrics.bandwidth_full import FullInputs, full_json
from app.metrics.calendar import days_between, end_of_day_utc, local_date, week_start, weeks_between
from app.metrics.calibration import (
    BarEntry,
    Check,
    RunLoad,
    bar_for_week,
    entry_from_row,
    is_calibration_run,
    plan_with_checks,
)
from app.metrics.judge import Judgement, read_credits
from app.metrics.keys import STATE_CHECK, STATE_NOW, STATE_TODAY, WELLNESS_KEYS, round_half_up
from app.metrics.load import load_rows
from app.metrics.manual import Override, read_overrides
from app.metrics.sleep import (
    NIGHT_UNTIL,
    NightStages,
    SleepFragment,
    night_seconds,
    night_spans,
    night_stages,
)
from app.metrics.weekly import WeekInput, WeekRow, week_rows
from app.metrics.wellness import Series, wellness_json
from app.metrics.wins import sleep_win, wins
from app.metrics.zones import Sample, edwards_load, zone_floors
from app.timeutil import from_utc_iso, local_day, now_utc, to_utc_iso

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Activity:
    id: str
    type: str
    start_utc: str
    end_utc: str
    distance_m: float | None
    hr_incomplete: bool
    samples: tuple[Sample, ...]
    day_local: date


@dataclass
class Inputs:
    activities: list[Activity] = field(default_factory=list)
    sleep_s: dict[date, int] = field(default_factory=dict)
    nights: dict[date, NightSignal] = field(default_factory=dict)
    stages: dict[date, NightStages] = field(default_factory=dict)
    spans: dict[date, tuple[datetime, datetime]] = field(default_factory=dict)
    steps: dict[date, int] = field(default_factory=dict)
    wellness: Series = field(default_factory=dict)
    book_dates: list[date] = field(default_factory=list)
    pushes_utc: list[datetime] = field(default_factory=list)
    bar_history: list[BarEntry] = field(default_factory=list)
    manual: dict[date, Override] = field(default_factory=dict)
    formerly_manual: list[date] = field(default_factory=list)
    judged: dict[date, Judgement] = field(default_factory=dict)
    daybreak: dict[date, DaybreakSession] = field(default_factory=dict)

    def first_day(self) -> date | None:
        candidates = [a.day_local for a in self.activities]
        candidates += list(self.sleep_s) + list(self.steps) + list(self.manual)
        candidates += self.formerly_manual + list(self.judged) + list(self.daybreak)
        for values in self.wellness.values():
            candidates += list(values)
        return min(candidates) if candidates else None


@dataclass(frozen=True)
class RecomputeResult:
    today_local: str
    now_utc: str
    first_day: str
    days_written: int
    weeks_written: int
    calibrations_added: int


def _sample_bpm(row: HrSampleRow) -> float | None:
    if row.bpm_avg is not None:
        return float(row.bpm_avg)
    if row.bpm_min is not None and row.bpm_max is not None:
        return (float(row.bpm_min) + float(row.bpm_max)) / 2
    return None


def read_inputs(conn: sqlite3.Connection, settings: Settings) -> Inputs:
    tz = settings.home_tz
    inputs = Inputs()
    samples: dict[str, list[Sample]] = {}
    for activity_id, series in active_hr_samples(conn).items():
        samples[activity_id] = [Sample(row.ts_utc, _sample_bpm(row)) for row in series]
    for row in conn.execute(
        active_activities_sql(
            "id, type, start_utc, end_utc, distance_m, hr_incomplete", order="start_utc, id"
        )
    ):
        inputs.activities.append(
            Activity(
                row["id"],
                str(row["type"]),
                row["start_utc"],
                row["end_utc"],
                float(row["distance_m"]) if row["distance_m"] is not None else None,
                bool(row["hr_incomplete"]),
                tuple(samples.get(row["id"], ())),
                local_date(row["start_utc"], tz),
            )
        )
    fragments = [
        SleepFragment(
            date.fromisoformat(row["wake_day_local"]),
            row["start_utc"],
            int(row["asleep_s"]),
            str(row["source"]),
            row["end_utc"],
            row["deep_s"],
            row["rem_s"],
            row["awake_s"],
        )
        for row in conn.execute(
            "SELECT wake_day_local, start_utc, end_utc, asleep_s, source, deep_s, rem_s, awake_s "
            "FROM sleep_sessions "
            "WHERE asleep_s IS NOT NULL ORDER BY wake_day_local, start_utc, source"
        )
    ]
    inputs.sleep_s = night_seconds(fragments, tz)
    inputs.stages = night_stages(fragments, tz)
    inputs.spans = night_spans(fragments, tz)
    inputs.nights = night_signals(
        inputs.spans,
        [
            (from_utc_iso(row["minute_utc"]), float(row["hr_avg"]))
            for row in conn.execute(
                "SELECT minute_utc, hr_avg FROM hr_minutes WHERE hr_avg IS NOT NULL"
            )
        ],
    )
    for row in conn.execute("SELECT day_local, steps FROM steps_daily"):
        inputs.steps[date.fromisoformat(row["day_local"])] = int(row["steps"])
    for row in conn.execute("SELECT day_local, metric, value FROM wellness_daily"):
        name = WELLNESS_KEYS.get(row["metric"])
        if name is not None:
            inputs.wellness.setdefault(name, {})[date.fromisoformat(row["day_local"])] = float(
                row["value"]
            )
    for row in conn.execute("SELECT read_at, date_added FROM books"):
        when = books_rules.effective_date(row["read_at"], row["date_added"], settings)
        if when is not None:
            inputs.book_dates.append(when)
    for row in conn.execute(
        "SELECT received_at_utc FROM raw_archive AS r WHERE source = ? AND parsed_ok = 1 "
        "AND EXISTS (SELECT 1 FROM ingest_log AS l "
        "WHERE l.raw_archive_id = r.id AND l.workouts_seen > 0)",
        (HEALTH_SOURCE,),
    ):
        inputs.pushes_utc.append(from_utc_iso(row["received_at_utc"]))
    for row in conn.execute("SELECT * FROM load_bar_history ORDER BY effective_from_week"):
        inputs.bar_history.append(entry_from_row(dict(row)))
    inputs.manual = read_overrides(conn)
    inputs.judged = read_credits(conn)
    inputs.daybreak = {
        date.fromisoformat(session.day_local): session
        for session in read_sessions(conn)
        if session.credits
    }
    inputs.formerly_manual = [
        date.fromisoformat(row["day_local"])
        for row in conn.execute(
            "SELECT day_local FROM daily_metrics "
            "WHERE json_extract(metrics_json, '$.manual_workout') = 1 "
            "OR json_extract(metrics_json, '$.judged_workout') = 1 "
            "OR json_extract(metrics_json, '$.daybreak_workout') = 1"
        )
        if date.fromisoformat(row["day_local"]) not in inputs.manual
    ]
    return inputs


def activity_loads(activities: list[Activity], settings: Settings) -> dict[str, float | None]:
    """Edwards load per activity id; None without samples or when ingest flagged the trace."""
    floors = zone_floors(settings.hr_max, settings.zones_pct)
    gap = settings.metrics.max_sample_gap_s
    loads: dict[str, float | None] = {}
    for activity in activities:
        if activity.hr_incomplete or not activity.samples:
            loads[activity.id] = None
        else:
            loads[activity.id] = edwards_load(list(activity.samples), activity.end_utc, floors, gap)
    return loads


def scored_days(conn: sqlite3.Connection, settings: Settings) -> set[str]:
    """Days with an activity at or over the week's bar, scored from the raw series now
    rather than read from `daily_metrics`, so a day pushed since the last recompute is
    never sent to the judge."""
    inputs = read_inputs(conn, settings)
    loads = activity_loads(inputs.activities, settings)
    out: set[str] = set()
    for activity in inputs.activities:
        load = loads[activity.id]
        if load is None:
            continue
        week = week_start(activity.day_local).isoformat()
        if load >= bar_for_week(inputs.bar_history, week, settings.workout.load_bar)[0]:
            out.add(activity.day_local.isoformat())
    return out


def _merge_row(
    conn: sqlite3.Connection, table: str, key_column: str, key: str, values: dict[str, object]
) -> bool:
    row = conn.execute(
        f'SELECT metrics_json FROM "{table}" WHERE "{key_column}" = ?', (key,)
    ).fetchone()
    existing: dict[str, object] = {}
    if row is not None:
        loaded = json.loads(row["metrics_json"])
        if isinstance(loaded, dict):
            existing = loaded
    merged = {**existing, **values}
    encoded = json.dumps(merged, sort_keys=True)
    if row is not None and encoded == row["metrics_json"]:
        return False
    conn.execute(
        f'INSERT INTO "{table}" ("{key_column}", metrics_json) VALUES (?, ?) '
        f'ON CONFLICT ("{key_column}") DO UPDATE SET metrics_json = excluded.metrics_json',
        (key, encoded),
    )
    return True


def _write_calibrations(conn: sqlite3.Connection, entries: list[BarEntry]) -> int:
    added = 0
    for entry in entries:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO load_bar_history "
            "(effective_from_week, value, source_ids_json, decided_at_utc) VALUES (?, ?, ?, ?)",
            (
                entry.effective_from_week,
                entry.value,
                json.dumps(list(entry.source_ids)),
                entry.decided_at_utc,
            ),
        )
        added += cursor.rowcount
    return added


def _resolve_clock(
    settings: Settings, today_local: str | None, now: datetime | None
) -> tuple[date, datetime]:
    if now is None and today_local is None:
        moment = now_utc()
        return date.fromisoformat(local_day(moment, settings.home_tz)), moment
    if now is None:
        day = date.fromisoformat(today_local or "")
        return day, end_of_day_utc(day, settings.home_tz).astimezone(UTC)
    moment = now.astimezone(UTC)
    day = (
        date.fromisoformat(today_local)
        if today_local
        else date.fromisoformat(local_day(moment, settings.home_tz))
    )
    return day, moment


def compute_rows(
    inputs: Inputs, settings: Settings, today: date, now: datetime
) -> tuple[list[BarEntry], list[WeekRow], dict[str, dict[str, object]], list[Check]]:
    """Pure: the calibration history, the week rows, the daily JSON per day and the
    load-bar re-checks since the last decision."""
    tz = settings.home_tz
    now_iso = to_utc_iso(now)
    activities = [a for a in inputs.activities if a.day_local <= today]
    loads = activity_loads(activities, settings)
    runs = [
        RunLoad(a.id, a.end_utc, loads[a.id] or 0.0)
        for a in activities
        if is_calibration_run(a.type, a.distance_m, loads[a.id]) and a.end_utc <= now_iso
    ]
    history, checks = plan_with_checks(inputs.bar_history, runs, settings, today)

    first = min(inputs.first_day() or today, today)
    bars = {
        week: bar_for_week(history, week.isoformat(), settings.workout.load_bar)
        for week in weeks_between(first, today)
    }

    def is_quality(activity: Activity) -> bool:
        load = loads[activity.id]
        return load is not None and load >= bars[week_start(activity.day_local)][0]

    by_day: dict[date, list[Activity]] = {}
    for activity in activities:
        by_day.setdefault(activity.day_local, []).append(activity)
    manual = {day: row for day, row in inputs.manual.items() if first <= day <= today}
    credited_by_hand = {
        day: row
        for day, row in manual.items()
        if not any(is_quality(a) for a in by_day.get(day, []))
    }
    daybreak = {day: row for day, row in inputs.daybreak.items() if first <= day <= today}
    credited_by_daybreak = {
        day: row.ended_at_utc or to_utc_iso(end_of_day_utc(day, tz))
        for day, row in daybreak.items()
        if day not in manual and not any(is_quality(a) for a in by_day.get(day, []))
    }
    judged = {day: row for day, row in inputs.judged.items() if first <= day <= today}
    credited_by_judge = {
        day: row
        for day, row in judged.items()
        if day not in manual
        and day not in daybreak
        and not any(is_quality(a) for a in by_day.get(day, []))
    }

    week_inputs = [
        WeekInput(
            week,
            tuple(
                a.end_utc for a in activities if week_start(a.day_local) == week and is_quality(a)
            )
            + tuple(
                row.created_at_utc
                for day, row in credited_by_hand.items()
                if week_start(day) == week
            )
            + tuple(
                finished
                for day, finished in credited_by_daybreak.items()
                if week_start(day) == week
            )
            + tuple(
                row.created_at_utc
                for day, row in credited_by_judge.items()
                if week_start(day) == week
            ),
            bar,
            source,
        )
        for week, (bar, source) in bars.items()
    ]
    weeks = week_rows(
        week_inputs,
        settings.week_target_for,
        now,
        inputs.pushes_utc,
        settings.metrics.week_close_grace_hours,
        tz,
    )

    days = list(days_between(first, today))

    def trimp(day: date) -> float:
        scored = [loads[a.id] for a in by_day.get(day, []) if loads[a.id] is not None]
        credited = day in credited_by_hand or day in credited_by_daybreak
        if not scored and (credited or day in credited_by_judge):
            return bars[week_start(day)][0]
        return sum(scored)

    load_by_day = dict(zip(days, load_rows([trimp(day) for day in days]), strict=True))

    sleep_hours_by_day = {
        day: round_half_up(seconds / 3600, 2) for day, seconds in inputs.sleep_s.items()
    }

    local_now = now.astimezone(ZoneInfo(tz))
    full_inputs = FullInputs(
        sleep_hours=sleep_hours_by_day,
        nights=inputs.nights,
        stages=inputs.stages,
        onsets={day: span[0] for day, span in inputs.spans.items()},
        hrv_ms=inputs.wellness.get("hrv_ms", {}),
        resting_hr=inputs.wellness.get("resting_hr", {}),
        load_balance={day: load.balance for day, load in load_by_day.items()},
        load_chronic={day: load.chronic for day, load in load_by_day.items()},
        load_trimp={day: load.trimp for day, load in load_by_day.items()},
        steps=inputs.steps,
        daylight_min=inputs.wellness.get("daylight_min", {}),
        tz=tz,
    )

    daily: dict[str, dict[str, object]] = {}
    for day in days:
        todays = by_day.get(day, [])
        scored = [loads[a.id] for a in todays if loads[a.id] is not None]
        by_hand = manual.get(day)
        by_daybreak = daybreak.get(day)
        by_judge = credited_by_judge.get(day)
        quality = any(is_quality(a) for a in todays) or day in credited_by_hand
        quality = quality or day in credited_by_daybreak or by_judge is not None
        asserted = by_hand or by_daybreak or by_judge
        asleep = inputs.sleep_s.get(day)
        sleep_hours = round_half_up(asleep / 3600, 2) if asleep is not None else None
        slept = sleep_win(sleep_hours, settings.sleep_target_hours, settings.sleep_max_hours)
        finished = books_rules.finished_on(inputs.book_dates, day)
        load = load_by_day[day]
        row: dict[str, object] = {
            "quality_workout": quality,
            "workout_count": max(len(todays), 1) if asserted else len(todays),
            "workout_load": max(scored) if scored else None,
            "workout_ids": [a.id for a in todays],
            "manual_workout": by_hand is not None,
            "manual_note": by_hand.note if by_hand else None,
            "judged_workout": by_judge is not None,
            "judged_reason": by_judge.reason if by_judge else None,
            "daybreak_workout": by_daybreak is not None,
            "daybreak_kind": by_daybreak.kind if by_daybreak else None,
            "sleep_hours": sleep_hours,
            "sleep_win": slept,
            "steps": inputs.steps.get(day),
            "books_ytd": books_rules.books_ytd(inputs.book_dates, day),
            "book_finished_today": finished,
            "wins": wins(slept, quality, finished),
            "load_trimp": load.trimp,
            "load_acute": load.acute,
            "load_chronic": load.chronic,
            "load_balance": load.balance,
        }
        row.update(wellness_json(inputs.wellness, day, settings))
        awaiting = day == today and local_now.date() == today and local_now.time() < NIGHT_UNTIL
        row.update(bandwidth_json(day, sleep_hours_by_day, inputs.nights, awaiting_night=awaiting))
        row.update(full_json(day, full_inputs, awaiting_night=awaiting))
        daily[day.isoformat()] = row
    return history, weeks, daily, checks


def _record_check(conn: sqlite3.Connection, check: Check) -> None:
    """Keep the latest re-check in metrics_state; log it once, when it is new."""
    row = conn.execute("SELECT value FROM metrics_state WHERE key = ?", (STATE_CHECK,)).fetchone()
    if row is not None and row["value"] == check.describe():
        return
    conn.execute(
        "INSERT INTO metrics_state (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (STATE_CHECK, check.describe()),
    )
    log.info("load bar re-check %s", check.describe())


def recompute(
    conn: sqlite3.Connection,
    settings: Settings,
    today_local: str | None = None,
    now: datetime | None = None,
) -> RecomputeResult:
    """Recompute and store every row. `today_local` and `now` default to the clock; a
    `today_local` given alone means the end of that home-timezone day."""
    today, moment = _resolve_clock(settings, today_local, now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        inputs = read_inputs(conn, settings)
        history, weeks, daily, checks = compute_rows(inputs, settings, today, moment)
        added = _write_calibrations(conn, history[len(inputs.bar_history) :])
        if checks:
            _record_check(conn, checks[-1])
        days_written = sum(
            _merge_row(conn, "daily_metrics", "day_local", day, row) for day, row in daily.items()
        )
        weeks_written = sum(
            _merge_row(conn, "weekly_metrics", "week_start_local", w.week_start, w.as_json())
            for w in weeks
        )
        for key, value in ((STATE_TODAY, today.isoformat()), (STATE_NOW, to_utc_iso(moment))):
            conn.execute(
                "INSERT INTO metrics_state (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return RecomputeResult(
        today.isoformat(),
        to_utc_iso(moment),
        min(inputs.first_day() or today, today).isoformat(),
        days_written,
        weeks_written,
        added,
    )


def last_run(conn: sqlite3.Connection) -> tuple[str, str] | None:
    """(today_local, now_utc) of the last recompute, or None when it never ran."""
    rows = {
        row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM metrics_state")
    }
    if STATE_TODAY in rows and STATE_NOW in rows:
        return rows[STATE_TODAY], rows[STATE_NOW]
    return None
