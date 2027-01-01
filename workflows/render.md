# render — frames, clips, and the eye test

Owner: Diego Almeida. QA: Lucía Ferrer. Tool: `tools/render.py`. Skill: `/frame-preview`.

## What it does

Renders the five rotation screens (Today, City, Week, Month, Books + summary) and the three celebration
clips (sparkle, great-day, party) to files, raw and through the LED gamma emulator, at 1x and enlarged.
Nothing is sent to a device and nothing leaves the machine.

## Commands

```sh
# a fixture day (the test path; "now" comes from the fixture file)
uv run python -m tools.render --fixture fixtures/days/<combo>.json --out data/preview/<combo>

# a real day from the database ("now" is the clock; override with --now)
uv run python -m tools.render --date 2026-10-02 --scale 8
uv run python -m tools.render --date 2026-10-02 --now 2026-10-02T16:00:00Z --out data/preview/x
```

`--out` defaults to `data/preview/<combo or date>`. `--scale` (default 8, minimum 2) names the
enlarged files; the 1x files are always written.

## Files written

One folder per screen, in rotation order, then the celebrations:

```
<out>/today/    <out>/city/    <out>/week/    <out>/month/    <out>/books/    <out>/sparkle/    <out>/great-day/    <out>/party/
```

Each folder holds:

| File | What |
|---|---|
| `frame_1x.png` | the 64x64 frame the device would get (a clip's poster frame) |
| `frame_8x.png` | the same, enlarged, for inspecting pixels |
| `frame_gamma_1x.png` | through the LED gamma emulator at native size: **the one to judge** |
| `frame_gamma_8x.png` | emulator output enlarged |
| `clip_1x.gif`, `clip_8x.gif`, `clip_gamma_1x.gif`, `clip_gamma_8x.gif` | only when the clip has more than one frame, with each frame's own duration |
| `page_<n>_1x.png`, `page_<n>_gamma_1x.png` | only for a paged screen (City, Month with a feature, Books): every page as its own still, so each can be judged at 1x |

Which screens animate: Books when the summary needs more than one page (two word-wrapped
lines per page, 2 s each; a 110-character line is about seven pages); Week never (a stale
Claude reading is a still: amber dot, amber age line in place of the reset line); Today never; City is always paged (weather 6 s, lines 6 s, then 5 s for each of up to three
affected lines) unless there is no city status, which is one still; Month is
two pages (the plate 6 s, the calendar 6 s) when a feature is stored, else the calendar
alone; all three celebrations always. No clip may exceed 59 frames, the most one device animation is assumed
to hold; a test holds every fixture to it and the Pixoo adapter refuses a longer clip.

What the screens say when data is thin. Today's dot label states the dot, not the day:
"WORKOUT DONE" or "DOT NO DATA", and a day without a dot says why from its own row: "NO
WORKOUT" (`workout_count` 0), "NO HR DATA" (a workout with no `workout_load`), or "LOAD
62/100" (`workout_load` floored against the week's `load_bar`); "NO DOT YET" only when the
row carries none of those. "NO WORKOUT" needs a day a push has covered (it has sleep or steps); the row the
engine writes before any push says nothing. The Week screen reads top to bottom: the week's
dots as planets (an earned workout is a planet in the dot's colour, an unearned one an empty orbit;
they never touch, whatever the target; a workout past the target adds a place, six at most, and
six bring a ringed seventh under the row, whose fifth and sixth also show on Today and Books),
the weeks-hit streak under them, the Claude usage bar at the
bottom.

Pages and grounds (2026-11-15; `notes.txt § Design` has the reasons). Every rotation page is laid
edge to edge on one colour: the weekday's ground (`palette.day_ground`), or for Weather its sky over
a deeper floor (`city.weather_grounds`). Words sit directly on it; `font.draw_text` keeps each one
legible on what it is laid on (`palette.legible_on`), and a colour that is itself the message (a
status red, an alert amber) is drawn exactly on a band made to carry it (`screens.band`). A
structural tone (a bar's track, a day to come) is a recess of the page (`screens.slot`), never
black. Today has two hills along its foot; Books is a two-shelf bookcase with the count in its
header (a goal of six or fewer sits on the top shelf alone); the Month calendar draws each day gone as a whole cell in what it earned (gold a workout,
violet sleep, a teal corner a book, grey for none) from the stored `wins`. Celebrations stay on
black. `tests/render/test_grounds.py` is the gate for the pages as the panel shows them; most other
render tests run on black through the `no_scenery` fixture.

Colour (2026-11-15, replacing one fixed accent per screen from 2026-10-05). The header word of
Today, Week and Books wears the weekday's accent, `palette.day_accent`: Monday coral, then amber,
gold, green, teal, sky, Sunday violet; the right-hand stamp
(weekday and date, `0 OF 3`, the year) stays TEXT, and the small field labels inside a screen
(`SLEEP`, `STEPS`, `CLAUDE`, `WK STREAK`) stay LABEL blue. City keeps its LABEL header and Month
its feature palette. On the shelf, a read book is its lit spine and every unread slot is one quiet tone, the month
theme's track (`theme.py`; TRACK without a feature), so the read books carry the colour and
the empty slots read as structure (Max, 2026-11-09; the per-spine tints at 0.18 before it read
as olive, maroon and slate on the panel). The summary is painted
in three voices by character (Max, 2026-10-05: the quotation in white, the author in gold,
his own clause in a third colour): a double-quoted quotation, marks included, in TEXT; the
`- Author` after a closing mark in GOLD to the end of its clause; and Max's own words around
the quote in `VOICE` cream (255, 212, 120; (255, 234, 181) on the panel, midway in warmth
between TEXT and GOLD). Colours are assigned on the wrapped text and drawn as runs, so a
quotation that crosses a line or a page keeps its colour on each; a summary with no quotation,
or an odd number of marks (a quotation the 220-character cut ran through), is all TEXT as
before.

The tool and the preview page always render all three celebrations so they can be looked at. One
the day's data did not earn is labelled `(sample)`; an earned party prints the week's stored
count and target.

## The Month screen

`app/render/month.py`. With a stored feature for the requested day's month (`app/month/`, one
authored theme a month, one 16x16 plate a day), a plate with a fact (every feature authored or
drafted since 2026-11-15): the day's plate at two LEDs a cell on a mat a shade deeper than the wall,
the caption in the palette's second colour, and the day's fact in capitals on up to three lines; the
feature's title gives its row to the fact. A plate without a fact (an older stored feature): the
title in the first colour, the plate at three LEDs a cell, the caption, and a rail of one pip per
day down each side. Either way the page hangs on the weekday's ground and is one page, as a rule
(Max, 2026-10-09); a `note` an older plate carries is never drawn. Text that would not fit is cut at a whole glyph; nothing is
drawn off the frame. Title and caption colours too dark for small text are lifted toward white.

The last page, every month, is the calendar (Max, 2026-10-07: "I really like this panel -
can we have this every month?"), drawn from the date alone: month name in a colour of its own
and the year, `M T W T F S S`, one 6x6 cell per day in Monday-first weeks, past days in the
month's colour dimmed, today white, days to come grey, up for `CALENDAR_MS` (6 s). No metric
is read. With no feature for that month (none generated yet, the model unavailable or over
budget, a stored row that no longer parses, the table missing) the calendar is the whole
screen, a still held for the dwell.

The month is always the requested day's. When Today falls back to yesterday on the first of a
month, the Month screen still shows the new month.

## The City screen

`app/render/city.py`, drawn from the view's `city` (`app/city/model.py`; `view_db` reads it with
`app.city.store.load_status` for the requested day). `--date` does not back-date it: the store
keeps only the latest transit and weather snapshot, and the day picks which weekday's alert
lines apply, so a past date renders today's city on that weekday. Pages:

- **weather**: the page is its sky. On the sky: the current temperature large, the condition
  drawn as one picture at the panel's own resolution, `H` and `L` on one line. An NWS alert is an
  amber band across the foot of the sky, one or two lines, with the compact hero above it (small
  icon, `H`/`L` stacked); it never takes the steps' temperatures. On the floor: six 3-hour steps:
  temperature, a small icon, a rain gauge and the hour. Steps past midnight are in the as-of colour
  behind a dotted rule. Temperatures are rounded half up; a gauge is `floor(percent * 5 / 100)` of
  5 px. A partly cloudy night shows a moon.
- **lines**: one row per line: its sign in the MTA colour with the name inside it (a nine-wide oval
  for a subway letter, a pill for a bus route; black ink on yellow lines, white elsewhere), and on
  the status board at the right the status as a word in its own colour: `OK` green, `WORK` amber (a
  clock mark when it starts later today), `DELAYS` red, `NO SERVICE` red (`NO SVC` beside the clock mark, where the
  whole word has no room). Seven rows at most; more
  lines end in `+N MORE`. Line names inside an alert's text are drawn as the same signs
  (`city.mark_lines`).
- **detail**, at most three: one per line that is not ok, most severe first, then in effect
  now before later: that line's row as the header and the alert's headline wrapped under it
  (body face, then small face, then cut with `...`). More affected lines than pages: the last
  page ends `+N MORE`.

All ok with no alert is two pages. A part never fetched says `WEATHER NO DATA` or `TRANSIT NO
DATA` on its page. A part older than `[city] stale_minutes` (45) replaces its page's header
with an amber `AS OF 2:05PM` (weekday and clock, `AS OF TUE 2:05P`, for earlier days, whole days past six; `AGE
UNKNOWN` when the time cannot be read), and detail pages carry it on their last line. No city
status at all is one still: `CITY`, the weekday and date, `NO DATA`. Every city page keeps its
header on row 2 in the small face.

## Fixtures

`fixtures/days/<day type>__<completeness>__<streak state>__<season>.json`. `daily_metrics` and
`weekly_metrics` have the same keys as the database rows (listed in `app/render/view.py`);
`now_utc` fixes the clock and `as_of_utc` is the last Health push. An optional `note` is for
the reader (two audit fixtures use it to say their summary lines are display data, never
summary-gate goldens). An optional `month_feature` names a file under `fixtures/month/`
(`sample-2026-10`, a hand-made moon over water); the loader re-dates that sample to the
fixture's own month, cutting its days to the month's length, so one sample serves any fixture
day. A fixture without the key renders the calendar. An optional `city` names a file under
`fixtures/city_view/` (`busy`, `all-ok`, `storm`, `stale`, `weather-only`: hand-written
display samples, not the raw payloads under `fixtures/city/`); the loader dates it to the
fixture's day and counts its `*_minutes_ago` back from the fixture's `now_utc`. A fixture
without the key renders `CITY NO DATA`. A key left out is a missing
value and must render as a stated fallback. Use a new cell each cycle (CLAUDE.md § Iteration Rule).
Every file in the folder is rendered and snapshot-tested, so a new fixture needs its goldens:
render it, look at it (next section), then run the `UPDATE_SNAPSHOTS=1` command and commit them.
Until then `tests/render/test_snapshots.py` fails for that fixture by design; nothing else does.

## The eye test

1. Render a new combo.
2. Open `frame_gamma_1x.png` for every screen at native size. Write down what each says in two
   seconds. Do not sign off from an 8x file.
3. `uv run pytest tests/render -q`. A changed snapshot is reviewed pixel by pixel; only then
   `UPDATE_SNAPSHOTS=1 uv run pytest tests/render/test_snapshots.py -q` and commit the PNGs.
4. Prove the bar gate still bites: `USAGE_BAR_MUTANT_REMAINING=1 uv run pytest tests/render -q`
   must fail. The golden case: 41.2 % fills `floor(0.412 * 60) = 24` px of the 60 px track.
5. With the API running, open `http://127.0.0.1:8080/preview?fixture=<combo>` or
   `/preview?date=YYYY-MM-DD`; it shows every screen as LED gamma 1x, LED gamma 8x, raw 1x, raw 8x.
6. For the desk view, open `/pixoo?fixture=<combo>` (next section) and watch one full rotation.

## The device page

`GET /pixoo` is the display as a Pixoo-64 on a desk: a dark bezel, a 64x64 matrix drawn as
round LEDs with black gaps and a soft glow, and the rotation running live the way the device
job runs it: Today → City → Week → Month → Books → one sparkle per small win the day earned
(workout, sleep, book) → the great day when that day has both its own quality workout and a
night in the sleep band (five stills at 300 ms: the moon and the badge apart, together in a
burst, a rainbow rising over them, closed, settled; "GREAT DAY") → the week-complete party once the week's target is met, repeating
(day, the day's city, week, month, year, then the wins). `app.render.rotation.sequence_names` is the one
definition; a restart begins at Today. A still holds for `device.screen_seconds` (6 s). Anything animated holds
for whole plays and is never replaced part way: Books until its summary has paged through
exactly once (2 s a page), City's pages once each (6 s, 6 s, then 5 s a detail page), Month's plate 6 s then the calendar 6 s, each sparkle one pass
of five stills at 300 ms (about 9 s on the device, each still's 1.45 s upload included; every still is its own picture: the icon rising on a streak, the burst of rays, the sparks and the label, the sparks falling wide with the icon's gesture, the icon settled among stars), the party one pass of six stills at 300 ms (about 10 s). On the device a paged screen goes as one still per page. The workout sparkle reads "WORKOUT DONE" on the bottom line, with no subtitle (Max, 2026-11-15), and once the week's target is met
it stays in the sequence every day through Sunday, and so does the party. `/preview` stays the engineering view; the
three pages link each other on their first line.

Rendering never moves into the browser. The page fetches `/pixoo/rotation.json` (screens in
order, one URL per frame with its duration, `hold_ms`, the as-of time, and the lookup tables)
and each frame as raw 64x64 PNG bytes from `/pixoo/frame/<screen>/<index>.png`, then maps
pixels to LEDs on a canvas with inline script: one disc per pixel, 70 % of the cell wide, over
faint unlit dots, with a glow made by drawing the 64x64 frame smoothed up to panel size at
55 % in additive mode under the discs. No external scripts, fonts, or assets.

Controls: date (defaults to today in the home timezone) or fixture, size 256/512/768 px,
brightness 10 to 100 %, LED gamma on/off (default on), pause, next screen. Brightness and
gamma are client-side: the server ships `led_lut(brightness=b)` for every step and the raw
`int(v * b)` table beside it, so dimming scales the PWM level before the panel curve exactly as
`led_gamma(frame, brightness=b)` does, and changing either redraws from cached pixels without
another request. The strip under the device shows all three celebrations with earned or sample
marked; a button plays either on the panel. The page starts at Today, as the device does.
`#screen=month` (or `today`, `city`, `week`, `books`, `win-sleep`, `party`) in the URL starts the
rotation on that screen so a screenshot can target one; a celebration the day did not earn
is played once as a sample instead. `#paused` holds it.

The tkinter window that drew the same look natively (`pixoo_window.py`, with its test) was
retired on 2026-10-07 and is in git history only (`_old/` is now empty): the real panel has been on the LAN since 2026-10-04 and
the `/preview` page covers the rest.

What the LED look cannot settle: the glow strength, dot size and unlit grey are a guess at a
panel nobody here has photographed; they are display chrome, not the emulator. Legibility is
still judged on `frame_gamma_1x.png` and on the device.

## Device

The Pixoo adapter (`app/render/adapters/pixoo.py`) has run against the real panel since 2026-10-04. It is called
by the `device_rotation` job, which is not registered while no host is set (`workflows/run-service.md` section 15), and by `tools.pixoo_check`. `[device] pixoo_host` in `config.toml` is `192.168.1.185`; empty means disabled.
Its HTTP client ignores proxy settings in the environment, so frames go to the LAN address only.

To verify on hardware:
- the emulator's curve (linear PWM, no firmware gamma), against a photograph of the panel;
- the 3x5 label font: several digits differ by a single LED (0/8, 5/6, 3/9, 6/8). They read
  in the emulator; whether they read on real LEDs from across the room is undecided until a
  photo, and the font stays as it is until then;
- the frame limit, per-frame speed and command names of the device's HTTP API.
