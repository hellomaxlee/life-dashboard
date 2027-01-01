"""Five and six to a row the weekly dot is 9 and 7 px across and still a planet (Max,
2026-12-08: "make the five dots planets again"): a night side, one band, a one-LED glint.
The row has a place per target workout and one more per workout past it, six at most, each
planet its own colour (Max, 2027-01-01)."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.render.celebrate import party_clip
from app.render.frame import Color, new_frame
from app.render.palette import AMBER, BLACK, CORAL, DOTS, GOLD, GREEN, PINK, SKY, WHITE, dim
from app.render.screens import (
    BOOKS_PLANET,
    DOT_ROW_Y,
    FULL_ROW_Y,
    PLANET_MIN_RADIUS,
    SEVENTH_AT,
    SMALL_PLANET_RADIUS,
    TODAY_PLANET,
    dot_layout,
    draw_planet,
    planets_in_row,
    render_books,
    render_today,
    render_week,
)
from app.render.view import DayView

CX = CY = 20


def planet(radius: int, index: int = 0) -> dict[tuple[int, int], tuple[int, int, int]]:
    frame = new_frame(BLACK)
    draw_planet(frame, CX, CY, radius, CORAL, index)
    return {
        (x - CX, y - CY): frame.getpixel((x, y))
        for x in range(CX - 8, CX + 9)
        for y in range(CY - 8, CY + 9)
        if frame.getpixel((x, y)) != BLACK
    }


def test_six_to_a_row_is_the_smallest_planet():
    assert dot_layout(4)[1] >= PLANET_MIN_RADIUS
    assert dot_layout(5)[1] == 4
    assert dot_layout(6)[1] == SMALL_PLANET_RADIUS == 3


@pytest.mark.parametrize(
    ("dots", "places"), [(None, 4), (0, 4), (3, 4), (4, 4), (5, 5), (6, 6), (7, 6)]
)
def test_a_place_past_the_target_appears_only_once_earned(dots, places):
    assert planets_in_row(dots, 4) == places


@pytest.mark.parametrize("dots", [0, 3, 4, 5, 6, 7])
def test_the_week_row_draws_each_planet_in_its_own_colour(dots):
    view = DayView(day_local="2027-01-01", week_target=4, week_dots=dots)
    frame = render_week(view, datetime(2027, 1, 1, 17, tzinfo=UTC)).poster
    centres, radius = dot_layout(planets_in_row(dots, 4))
    row_y = FULL_ROW_Y if dots >= 6 else DOT_ROW_Y
    above = [frame.getpixel((cx, row_y - radius + 1)) for cx in centres]
    shown = [tone for tone in above if tone in DOTS]
    assert shown == list(DOTS[: min(dots, 6)]) and len(set(shown)) == len(shown)


def test_the_small_planets_of_six_are_planets_too():
    tones = Counter(planet(3).values())
    assert set(tones) == {CORAL, AMBER, WHITE, dim(CORAL, 0.5), dim(AMBER, 0.5)}
    assert tones[WHITE] == 1


def test_the_small_planet_has_a_night_side_one_band_and_one_glint():
    lit = planet(4)
    tones = Counter(lit.values())
    assert set(tones) == {CORAL, AMBER, WHITE, dim(CORAL, 0.5), dim(AMBER, 0.5)}
    assert tones[WHITE] == 1 and lit[(-2, -2)] == WHITE
    assert {dy for (_dx, dy), tone in lit.items() if tone in (AMBER, dim(AMBER, 0.5))} == {1}
    night = [at for at, tone in lit.items() if tone in (dim(CORAL, 0.5), dim(AMBER, 0.5))]
    assert night and all(dx * 0.8 + dy > 2.2 for dx, dy in night)
    assert tones[CORAL] > len(night), "mostly its own colour"


def test_neighbouring_small_planets_carry_the_band_on_different_rows():
    rows = [
        {dy for (_dx, dy), tone in planet(4, index).items() if tone == AMBER} for index in (0, 1, 2)
    ]
    assert rows == [{1}, {0}, {1}]


def test_under_the_small_size_it_is_the_plain_disc():
    assert set(planet(2).values()) == {CORAL}


NOW = datetime(2027, 1, 1, 17, tzinfo=UTC)


def changed(render, dots: int, **fields) -> set[tuple[int, int]]:
    """The pixels a screen draws differently at `dots` workouts than with none."""
    view = DayView(day_local="2027-01-01", week_target=4, week_dots=0, **fields)
    one, other = (render(replace(view, week_dots=n)) for n in (0, dots))
    return {
        (x, y)
        for x in range(64)
        for y in range(64)
        if one.getpixel((x, y)) != other.getpixel((x, y))
    }


def around(at: tuple[int, int]) -> set[tuple[int, int]]:
    return {(at[0] + dx, at[1] + dy) for dx in range(-3, 4) for dy in range(-3, 4)}


@pytest.mark.parametrize("hours", [None, 4.0, 6.9, 9.8, 12.4, 15.9])
def test_the_fifth_planet_is_in_todays_sky_clear_of_every_number(hours):
    def today(view):
        return render_today(view, NOW).poster

    assert not changed(today, 4, sleep_hours=hours)
    fifth = changed(today, 5, sleep_hours=hours)
    assert fifth and fifth <= around(TODAY_PLANET) and changed(today, 6, sleep_hours=hours) == fifth
    bare = today(DayView(day_local="2027-01-01", week_target=4, sleep_hours=hours))
    ground = bare.getpixel((0, 0))
    assert {bare.getpixel(at) for at in around(TODAY_PLANET)} == {ground}, "nothing is under it"


@pytest.mark.parametrize("target", [6, 12])
def test_the_sixth_planet_hangs_over_the_lamp_on_books(target):
    def books(view):
        return render_books(view).poster

    for dots in (4, 5):
        assert not changed(books, dots, books_target=target, books_ytd=target)
    sixth = changed(books, 6, books_target=target, books_ytd=target)
    assert sixth and sixth <= around(BOOKS_PLANET)
    bare = books(DayView(day_local="2027-01-01", books_target=target, books_ytd=target))
    assert {bare.getpixel(at) for at in around(BOOKS_PLANET)} == {bare.getpixel((0, 10))}


def test_all_six_bring_a_ringed_seventh_and_five_do_not():
    def at_seventh(dots: int) -> Color:
        view = DayView(day_local="2027-01-01", week_target=4, week_dots=dots)
        return render_week(view, NOW).poster.getpixel((SEVENTH_AT[0], SEVENTH_AT[1] - 2))

    assert [at_seventh(n) == GREEN for n in (4, 5, 6, 7)] == [False, False, True, True]
    below = render_week(DayView(day_local="2027-01-01", week_target=4, week_dots=6), NOW).poster
    assert {below.getpixel((x, 26)) for x in range(64)} == {below.getpixel((0, 0))}
    assert {below.getpixel((x, 16)) for x in range(64)} == {below.getpixel((0, 0))}


def test_a_week_with_a_higher_target_has_no_bonus_planets_within_it():
    view = DayView(day_local="2026-12-10", week_target=5, week_dots=5)
    bare = replace(view, week_dots=0)
    assert render_today(view, NOW).poster.tobytes() == render_today(bare, NOW).poster.tobytes()


@pytest.mark.parametrize(
    ("render", "dots", "at", "colour"),
    [(render_today, 5, TODAY_PLANET, PINK), (render_books, 6, BOOKS_PLANET, SKY)],
)
def test_a_bonus_planet_wears_its_own_colour_away_from_the_row(render, dots, at, colour):
    view = DayView(day_local="2027-01-01", week_target=4, week_dots=dots)
    assert render(view).poster.getpixel((at[0], at[1] - 2)) == colour


def test_the_seventh_planet_has_its_ring_on_both_sides_and_across_its_face():
    view = DayView(day_local="2027-01-01", week_target=4, week_dots=6)
    frame = render_week(view, NOW).poster
    cx, cy = SEVENTH_AT
    box = [(x, y) for x in range(64) for y in range(17, 27)]
    gold = {(x - cx, y - cy) for x, y in box if frame.getpixel((x, y)) == GOLD}
    assert min(dx for dx, _ in gold) <= -7 and max(dx for dx, _ in gold) >= 7
    assert any(abs(dx) <= 1 and dy > 0 for dx, dy in gold), "in front of the face"
    assert not any(abs(dx) <= 1 and dy < 0 for dx, dy in gold), "behind the top"


@pytest.mark.parametrize(("dots", "discs"), [(4, 4), (5, 5), (6, 6), (7, 6)])
def test_the_party_has_a_planet_for_every_place_in_the_row(dots, discs):
    landed = party_clip(dots, 4).frames[1]
    centres, _ = dot_layout(discs)
    assert all(landed.getpixel((cx, DOT_ROW_Y)) != (0, 0, 0) for cx in centres)
    row = "".join("." if landed.getpixel((x, DOT_ROW_Y)) == (0, 0, 0) else "#" for x in range(64))
    assert len([run for run in row.split(".") if run]) == discs
