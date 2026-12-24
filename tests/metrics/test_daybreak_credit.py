"""A day daybreak recorded as done is credited with a quality workout (notes.txt § Goal
model, Daybreak credit). The week is tests/metrics/test_manual.py's: bar 100, dots on Mon 21
and Wed 23, a 60-load lift on Thu 24, a no-HR walk on Sat 26, nothing on Fri 25, closed by
Monday's push with two dots. Each case adds daybreak sessions and reads what changes.
"""

from __future__ import annotations

from datetime import date

from app.ingest.daybreak import Pull, Session, store_pull
from app.metrics import manual
from app.metrics.engine import recompute
from app.metrics.keys import DAILY_KEYS
from app.render.view_db import view_from_db
from tests.metrics.golden import apply_inputs, metrics_rows
from tests.metrics.test_manual import INPUTS, NOW, RECORDED, TODAY, lift, rows, seeded
from tools.replay import snapshot

__all__ = ["seeded"]
FINISHED = "T11:58:03Z"


def session(day: str, kind: str = "strength", done: bool = True, ended: bool = True) -> Session:
    return Session(day, kind, done, day + FINISHED if ended else None)


def record(conn, settings, *sessions: Session, first: str = "2026-09-01") -> None:
    store_pull(conn, Pull(first, "2026-10-05", tuple(sessions)))
    recompute(conn, settings, TODAY, NOW)


def test_the_baseline_carries_the_two_keys_and_no_credit(seeded):
    daily, week = rows(seeded)
    assert week["quality_workouts"] == 2
    assert daily["2026-09-25"]["daybreak_workout"] is False
    assert daily["2026-09-25"]["daybreak_kind"] is None
    assert {"daybreak_workout", "daybreak_kind"} <= DAILY_KEYS
    assert len(INPUTS["activities"]) == 4


def test_a_done_day_with_nothing_else_is_the_third_dot_and_the_streak_follows(seeded, settings):
    record(seeded, settings, session("2026-09-25", "run"))
    daily, week = rows(seeded)
    day = daily["2026-09-25"]
    assert day["quality_workout"] is True
    assert day["workout_count"] == 1 and day["workout_ids"] == []
    assert day["workout_load"] is None
    assert day["daybreak_workout"] is True and day["daybreak_kind"] == "run"
    assert day["manual_workout"] is False and day["judged_workout"] is False
    assert day["wins"] == ["workout"]
    assert day["load_trimp"] == 100.0
    assert (week["quality_workouts"], week["week_hit"], week["weeks_hit_streak"]) == (3, True, 1)
    assert week["week_complete_at"] == "2026-09-25T11:58:03Z"
    view = view_from_db(seeded, settings, "2026-09-25")
    assert view.today_dot is True and view.week_dots == 3


def test_a_done_day_with_a_no_hr_workout_keeps_the_real_count_and_credits_the_bar(seeded, settings):
    record(seeded, settings, session("2026-09-26", "long_run"))
    day = rows(seeded)[0]["2026-09-26"]
    assert day["quality_workout"] is True and day["daybreak_workout"] is True
    assert day["workout_count"] == 1 and day["workout_ids"] == ["W-26"]
    assert day["workout_load"] is None and day["load_trimp"] == 100.0
    assert rows(seeded)[1]["quality_workouts"] == 3


def test_a_done_day_under_the_bar_gets_the_dot_and_keeps_its_measured_load(seeded, settings):
    record(seeded, settings, session("2026-09-24"))
    daily, week = rows(seeded)
    day = daily["2026-09-24"]
    assert day["quality_workout"] is True and day["daybreak_workout"] is True
    assert day["workout_load"] == 60.0 and day["load_trimp"] == 60.0
    assert week["quality_workouts"] == 3


def test_a_done_day_already_scored_changes_nothing_but_the_daybreak_keys(seeded, settings):
    before_daily, before_week = rows(seeded)
    record(seeded, settings, session("2026-09-21"))
    daily, week = rows(seeded)
    day = dict(daily["2026-09-21"])
    assert day.pop("daybreak_workout") is True and day.pop("daybreak_kind") == "strength"
    before = dict(before_daily["2026-09-21"])
    before.pop("daybreak_workout"), before.pop("daybreak_kind")
    assert day == before
    assert week == before_week and week["quality_workouts"] == 2


def test_rest_days_and_days_not_done_credit_nothing(seeded, settings):
    before = snapshot(seeded, derived=True, authored=False)
    record(
        seeded,
        settings,
        session("2026-09-25", "strength", done=False, ended=False),
        session("2026-09-27", "rest"),
    )
    after = snapshot(seeded, derived=True, authored=False)
    assert len(after.pop("daybreak_sessions")) == 2 and "daybreak_sessions" not in before
    assert after == before
    assert rows(seeded)[1]["quality_workouts"] == 2


def test_an_override_and_a_done_day_are_one_dot_timed_by_the_override(seeded, settings):
    manual.add_override(seeded, "2026-09-25", "4 mile run", RECORDED)
    record(seeded, settings, session("2026-09-25", "run"))
    daily, week = rows(seeded)
    day = daily["2026-09-25"]
    assert day["manual_workout"] is True and day["daybreak_workout"] is True
    assert day["workout_count"] == 1 and day["load_trimp"] == 100.0
    assert week["quality_workouts"] == 3
    assert week["week_complete_at"] == "2026-09-29T13:30:00Z"


def test_a_judged_yes_on_a_done_day_is_not_a_second_dot_nor_the_days_credit(seeded, settings):
    seeded.execute(
        "INSERT INTO judged_workouts (day_local, verdict, confidence, reason, model, "
        "inputs_hash, created_at_utc) VALUES ('2026-09-25', 'yes', 0.9, 'a long bout', 'm', "
        "'h', '2026-09-29T13:30:00Z')"
    )
    record(seeded, settings, session("2026-09-25", "hiit"))
    daily, week = rows(seeded)
    day = daily["2026-09-25"]
    assert day["daybreak_workout"] is True and day["judged_workout"] is False
    assert day["judged_reason"] is None
    assert week["quality_workouts"] == 3
    assert week["week_complete_at"] == "2026-09-25T11:58:03Z"


def test_a_done_day_with_no_finish_time_is_timed_at_the_end_of_its_day(seeded, settings):
    record(seeded, settings, session("2026-09-25", ended=False))
    assert rows(seeded)[1]["week_complete_at"] == "2026-09-26T03:59:59Z"


def test_a_real_workout_landing_later_on_a_done_day_is_still_one_dot(seeded, settings):
    record(seeded, settings, session("2026-09-25"))
    apply_inputs(seeded, {"activities": [lift("L-25", "2026-09-25 18:00", 40)]}, settings)
    recompute(seeded, settings, TODAY, NOW)
    daily, week = rows(seeded)
    day = daily["2026-09-25"]
    assert week["quality_workouts"] == 3
    assert day["workout_count"] == 1 and day["workout_ids"] == ["L-25"]
    assert day["workout_load"] == 120.0 and day["load_trimp"] == 120.0
    assert week["week_complete_at"] == "2026-09-25T22:40:00Z"


def test_a_day_reopened_in_daybreak_loses_the_credit_and_everything_reverts(seeded, settings):
    before = snapshot(seeded, derived=True, authored=False)
    record(seeded, settings, session("2026-09-25"))
    assert rows(seeded)[1]["quality_workouts"] == 3
    record(seeded, settings)
    assert snapshot(seeded, derived=True, authored=False) == before


def test_a_done_day_before_the_first_stored_day_gets_a_row_and_removal_clears_it(db, settings):
    record(db, settings, session("2026-09-01", "run"))
    daily = metrics_rows(db, "daily_metrics", "day_local")
    assert daily["2026-09-01"]["quality_workout"] is True
    assert (
        metrics_rows(db, "weekly_metrics", "week_start_local")["2026-08-31"]["quality_workouts"]
        == 1
    )
    record(db, settings)
    day = metrics_rows(db, "daily_metrics", "day_local")["2026-09-01"]
    assert day["quality_workout"] is False and day["daybreak_workout"] is False
    assert recompute(db, settings, TODAY, NOW).first_day == TODAY


def test_a_future_done_day_is_ignored(seeded, settings):
    """Today is Tuesday 2026-09-29; Saturday of the same week is not a dot yet."""
    record(seeded, settings, session("2026-10-03"))
    assert "2026-10-03" not in metrics_rows(seeded, "daily_metrics", "day_local")
    this_week = metrics_rows(seeded, "weekly_metrics", "week_start_local")["2026-09-28"]
    assert this_week["quality_workouts"] == 0 and this_week["week_complete_at"] is None


def test_recompute_twice_changes_nothing(seeded, settings):
    record(seeded, settings, session("2026-09-25"), session("2026-09-26", "long_run"))
    again = recompute(seeded, settings, TODAY, NOW)
    assert (again.days_written, again.weeks_written) == (0, 0)


def test_five_done_days_hit_a_five_dot_week_with_no_heart_rate_at_all(db, settings):
    """The week of 2026-12-07 is the first with a target of five (config.toml). Mon to Fri
    done in daybreak, Sat not done, Sun rest: five dots, hit once Monday's grace passes."""
    assert settings.week_target_for(date(2026, 12, 7)) == 5
    days = [f"2026-12-{d:02d}" for d in range(7, 12)]
    store_pull(
        db,
        Pull(
            "2026-12-01",
            "2026-12-15",
            (
                *(session(day) for day in days),
                session("2026-12-12", "long_run", done=False, ended=False),
                session("2026-12-13", "rest"),
            ),
        ),
    )
    recompute(db, settings, "2026-12-15")
    week = metrics_rows(db, "weekly_metrics", "week_start_local")["2026-12-07"]
    assert (week["quality_workouts"], week["week_hit"], week["weeks_hit_streak"]) == (5, True, 1)
    assert week["week_complete_at"] == "2026-12-11T11:58:03Z"
    daily = metrics_rows(db, "daily_metrics", "day_local")
    assert [daily[d]["quality_workout"] for d in (*days, "2026-12-12", "2026-12-13")] == [
        True,
        True,
        True,
        True,
        True,
        False,
        False,
    ]
    assert daily["2026-12-13"]["workout_count"] == 0


def test_a_day_daybreak_credits_is_never_sent_to_the_judge_if_it_runs_again(db, settings):
    """The judge is retired (`[judge] model = ""`); set again, it must not spend a call on a
    day whose verdict the engine would ignore."""
    from dataclasses import replace

    from app.metrics.job import judge_before
    from tests.metrics import test_judge

    assert settings.judge_model == "", "the shipped config judges nothing"
    judging = replace(settings, judge_model="fake")
    test_judge.seed(db)
    client = test_judge.FakeClient(test_judge.YES)
    store_pull(db, Pull(test_judge.DAY, test_judge.DAY, (session(test_judge.DAY, "hiit"),)))
    assert judge_before(db, judging, client, now=test_judge.NOW).judged == 0
    assert client.messages.calls == 0
    db.execute("DELETE FROM daybreak_sessions")
    assert judge_before(db, judging, client, now=test_judge.NOW).judged == 1
