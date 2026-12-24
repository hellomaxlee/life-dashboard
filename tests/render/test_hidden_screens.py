"""A rotation screen hidden until a day (Max, 2026-12-11: "get rid of the bookshelf/worm/quote
panel for the rest of 2026"): Books is off the panel through 2026-12-31 and back on 2027-01-01."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from app.config import DEFAULT_CONFIG_PATH, load_settings
from app.render.rotation import ROTATION_ORDER, sequence_names
from app.render.view import DayView
from app.render.view_db import view_from_db

SHIPPED = 'books = "2027-01-01"\n'


def test_the_shipped_config_hides_books_for_the_rest_of_2026():
    device = load_settings(DEFAULT_CONFIG_PATH).device
    assert device.hidden_until == (("books", date(2027, 1, 1)),)
    assert device.hidden_on(date(2026, 12, 11)) == ("books",)
    assert device.hidden_on(date(2026, 12, 31)) == ("books",)
    assert device.hidden_on(date(2027, 1, 1)) == ()


def test_a_hidden_screen_leaves_the_sequence_and_nothing_else_does():
    plain = DayView(day_local="2026-12-11")
    assert sequence_names(plain) == ROTATION_ORDER
    hidden = replace(plain, hidden_screens=("books",))
    assert sequence_names(hidden) == ("today", "city", "week", "month")
    wins = replace(hidden, today_dot=True, sleep_hours=8.0)
    assert sequence_names(wins)[:4] == ("today", "city", "week", "month")
    assert "books" not in sequence_names(wins) and "win-workout" in sequence_names(wins)


def test_the_view_carries_the_days_hidden_screens(db, settings):
    shipped = replace(
        settings, device=replace(settings.device, hidden_until=(("books", date(2027, 1, 1)),))
    )
    assert view_from_db(db, shipped, "2026-12-31").hidden_screens == ("books",)
    assert "books" not in sequence_names(view_from_db(db, shipped, "2026-12-31"))
    assert view_from_db(db, shipped, "2027-01-01").hidden_screens == ()
    assert "books" in sequence_names(view_from_db(db, shipped, "2027-01-01"))
    assert view_from_db(db, settings, "2026-12-31").hidden_screens == ()


@pytest.mark.parametrize(
    "entry", ['today = "2027-01-01"', 'shelf = "2027-01-01"', "books = 2027", 'books = "soon"']
)
def test_a_bad_hidden_entry_stops_the_boot(tmp_path, entry):
    text = DEFAULT_CONFIG_PATH.read_text()
    assert SHIPPED in text
    path = tmp_path / "config.toml"
    path.write_text(text.replace(SHIPPED, entry + "\n"))
    with pytest.raises(ValueError, match="device.hidden_until"):
        load_settings(path)


def test_no_table_hides_nothing(tmp_path):
    text = DEFAULT_CONFIG_PATH.read_text()
    path = tmp_path / "config.toml"
    path.write_text(text.replace("[device.hidden_until]\n" + SHIPPED, ""))
    assert load_settings(path).device.hidden_until == ()
