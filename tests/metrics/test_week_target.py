"""The weekly target by date (Max, 2026-12-08: five from the week of 2026-12-07); a week
before the change keeps the target it was scored against."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from app.config import DEFAULT_CONFIG_PATH, load_settings
from app.metrics.weekly import WeekInput, week_rows
from app.render.screens import dot_layout
from app.render.view import view_from_metrics

TZ = "America/New_York"


def test_the_shipped_target_is_five_from_december_and_four_from_the_new_years_week(settings):
    assert settings.week_target == 3
    assert settings.week_target_from == ((date(2026, 12, 7), 5), (date(2026, 12, 28), 4))
    assert settings.week_target_for(date(2026, 11, 30)) == 3
    assert settings.week_target_for(date(2026, 12, 7)) == 5
    assert settings.week_target_for(date(2026, 12, 21)) == 5
    assert settings.week_target_for(date(2026, 12, 28)) == 4
    assert settings.week_target_for(date(2027, 6, 7)) == 4


def test_the_latest_entry_on_or_before_the_week_wins(settings):
    two = replace(settings, week_target_from=((date(2026, 12, 7), 5), (date(2027, 1, 4), 4)))
    assert [two.week_target_for(date(2026, 12, 28)), two.week_target_for(date(2027, 1, 4))] == [
        5,
        4,
    ]


def _week(start: date, count: int) -> WeekInput:
    ends = tuple(f"{start.isoformat()}T1{i}:00:00Z" for i in range(count))
    return WeekInput(start, ends, 60.0, "placeholder")


def test_three_hits_the_week_before_the_change_and_not_the_week_of_it(settings):
    weeks = [
        _week(date(2026, 11, 30), 3),
        _week(date(2026, 12, 7), 3),
        _week(date(2026, 12, 14), 5),
    ]
    now = datetime(2026, 12, 28, 12, tzinfo=UTC)
    rows = week_rows(weeks, settings.week_target_for, now, [], 0, TZ)
    assert [(r.week_hit, r.weeks_hit_streak) for r in rows] == [(True, 1), (False, 0), (True, 1)]
    assert rows[0].week_complete_at == "2026-11-30T12:00:00Z"
    assert rows[1].week_complete_at is None
    assert rows[2].week_complete_at == "2026-12-14T14:00:00Z"


def test_the_frame_and_the_summary_take_the_target_of_the_days_own_week(settings, db):
    from app.summary.payload import build_payload

    assert view_from_metrics("2026-12-06", {}, {}, settings).week_target == 3
    assert view_from_metrics("2026-12-07", {}, {}, settings).week_target == 5
    assert build_payload(db, settings, "2026-12-07").data["week"]["target"] == 3
    assert build_payload(db, settings, "2026-12-09").data["week"]["target"] == 5


def test_five_dots_fit_the_frame_without_touching():
    centres, radius = dot_layout(5)
    assert len(centres) == 5 and centres[0] - radius >= 0 and centres[-1] + radius <= 63
    assert all(b - a > 2 * radius for a, b in zip(centres, centres[1:], strict=False))


@pytest.mark.parametrize(
    "entry",
    ["2026-12-07 = 0", '2026-12-07 = "5"', "2026-12-07 = 5.5", "2026-12-08 = 5", "december = 5"],
)
def test_a_bad_dated_target_stops_the_boot(tmp_path, entry):
    text = DEFAULT_CONFIG_PATH.read_text()
    assert "2026-12-07 = 5\n" in text
    path = tmp_path / "config.toml"
    path.write_text(text.replace("2026-12-07 = 5\n", entry + "\n"))
    with pytest.raises(ValueError, match="week.target_from"):
        load_settings(path)


def test_no_dated_table_means_one_target_for_every_week(tmp_path):
    text = DEFAULT_CONFIG_PATH.read_text()
    path = tmp_path / "config.toml"
    path.write_text(text.replace("[week.target_from]\n2026-12-07 = 5\n", ""))
    loaded = load_settings(path)
    assert loaded.week_target_from == () and loaded.week_target_for(date(2027, 1, 4)) == 3


def test_the_engine_stores_each_week_scored_against_its_own_target(db, settings):
    from app.metrics import manual
    from app.metrics.engine import recompute
    from tests.metrics.golden import metrics_rows

    recorded = datetime(2026, 12, 20, 15, tzinfo=UTC)
    days = ("2026-11-30", "2026-12-02", "2026-12-04", "2026-12-07", "2026-12-09", "2026-12-11")
    for day in days:
        manual.add_override(db, day, "run", recorded)
    recompute(db, settings, "2026-12-28", datetime(2026, 12, 28, 17, tzinfo=UTC))
    weekly = metrics_rows(db, "weekly_metrics", "week_start_local")
    before, after = weekly["2026-11-30"], weekly["2026-12-07"]
    assert (before["quality_workouts"], before["week_hit"], before["weeks_hit_streak"]) == (
        3,
        True,
        1,
    )
    assert (after["quality_workouts"], after["week_hit"], after["weeks_hit_streak"]) == (
        3,
        False,
        0,
    )
