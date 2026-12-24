"""A daybreak credit reaches the summary as `day.daybreak_workout`; the fallback copy for a
day credited that way never claims heart-rate load, a day whose measured load met the bar
still speaks of it, and the model's prompt is told what the flag means."""

from __future__ import annotations

from app.summary.fallback import candidates, fact_clause, fallback_line
from app.summary.gate import Recent, check_device_line
from app.summary.prompt import STABLE_SYSTEM_PROMPT
from tests.summary.conftest import payload_for

CELL = "train / sleep-missing / broken-last-week / off"
WEEK = {"quality_workouts": 2, "week_hit": None, "weeks_hit_streak": 0, "load_bar": 100.0}
LAST_WEEK = {"quality_workouts": 1, "week_hit": False, "weeks_hit_streak": 0, "load_bar": 100.0}
EARLIER_WEEK = {"quality_workouts": 3, "week_hit": True, "weeks_hit_streak": 2, "load_bar": 100.0}


def case(workout_load: float | None, **flags: bool) -> dict:
    return {
        "cell": CELL,
        "day": "2026-09-30",
        "daily_metrics": {
            "quality_workout": True,
            "workout_count": 1,
            "workout_load": workout_load,
            "daybreak_workout": True,
            "daybreak_kind": "long_run",
            **flags,
            "sleep_hours": None,
            "sleep_win": False,
            "day_flags": ["off"],
            "steps": 8412,
            "books_ytd": 3,
            "book_finished_today": False,
            "wins": ["workout"],
            "load_trimp": 100.0,
            "load_acute": 80.2,
            "load_chronic": 70.5,
            "load_balance": 1.14,
        },
        "weekly_metrics": WEEK,
        "last_week": LAST_WEEK,
        "earlier_week": EARLIER_WEEK,
    }


def test_the_payload_carries_the_flag_but_never_the_kind(db, settings):
    payload = payload_for(db, settings, case(None))
    assert payload.data["day"]["daybreak_workout"] is True
    assert "long_run" not in payload.text() and "daybreak_kind" not in payload.text()
    cell = payload.cell
    assert (cell.day_type, cell.completeness, cell.streak_state, cell.season) == (
        "train",
        "sleep-missing",
        "broken-last-week",
        "off",
    )


def test_fallback_for_a_daybreak_credited_day_says_so_and_never_speaks_of_load(db, settings):
    for load in (None, 60.0):
        payload = payload_for(db, settings, case(load))
        clause = fact_clause(payload)
        assert "in daybreak" in clause, clause
        for line in candidates(payload):
            assert "load" not in line.lower(), line
            assert "heart rate" not in line.lower(), line
        result = fallback_line(payload, Recent(), 0.5)
        assert result.gate.ok and not result.last_resort
        assert check_device_line(result.line, payload, Recent(), 0.5).ok


def test_a_day_whose_measured_load_met_the_bar_still_speaks_of_its_load(db, settings):
    clause = fact_clause(payload_for(db, settings, case(120.0)))
    assert "load 120" in clause and "daybreak" not in clause


def test_an_override_on_the_same_day_is_named_first_and_the_judge_last(db, settings):
    by_hand = fact_clause(payload_for(db, settings, case(None, manual_workout=True)))
    assert "by hand" in by_hand and "daybreak" not in by_hand
    judged = fact_clause(payload_for(db, settings, case(None, judged_workout=True)))
    assert "in daybreak" in judged and "judged" not in judged


def test_the_prompt_explains_the_flag():
    assert "`day.daybreak_workout` is true" in STABLE_SYSTEM_PROMPT
    assert "logged in daybreak" in STABLE_SYSTEM_PROMPT
