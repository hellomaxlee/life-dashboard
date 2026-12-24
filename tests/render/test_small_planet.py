"""Five to a row the weekly dot is 9 px across and still a planet (Max, 2026-12-08: "make
the five dots planets again"): a night side, one band, a one-LED glint."""

from __future__ import annotations

from collections import Counter

from app.render.frame import new_frame
from app.render.palette import AMBER, BLACK, CORAL, WHITE, dim
from app.render.screens import SMALL_PLANET_RADIUS, dot_layout, draw_planet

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


def test_five_to_a_row_is_the_small_planet_size():
    assert dot_layout(5)[1] == SMALL_PLANET_RADIUS == 4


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
    assert set(planet(3).values()) == {CORAL}
