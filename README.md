# Life Dashboard

A wall-mounted LED panel that shows my sleep, workouts, reading, weather, and transit delays as pixel art. It runs on a Divoom Pixoo 64 over the local network and is my first hardware project.

<img width="518" height="461" alt="Screenshot 2026-11-17 at 8 39 08 PM" src="https://github.com/user-attachments/assets/a5c278c3-2d64-43c4-97de-6e8ecdff1ee7" />

## What it shows

- Sleep and workout data from Apple Health, sent by the Health Auto Export app to a REST endpoint.
- Progress toward five workouts a week. Each earned workout is drawn as a planet, and one not yet earned is an empty orbit.
- Delays on the bus and train lines I use, from MTA alerts.
- Reading progress for the year, from my public Goodreads `read` shelf.
- Daily weather.
- A monthly feature: an illustrated plate with a fact a day, followed by a calendar of the month's wins.

![The five rotation screens: Today, Weather, Week, Month, Books](docs/images/rotation.png)

## Architecture

```mermaid
flowchart LR
    HAE["Health Auto<br/>Export"] -->|POST| ING["Ingest and<br/>dedupe"]
    GR["Goodreads<br/>shelf"] -->|daily poll| ING
    DBK["daybreak<br/>done days"] -->|poll| ING
    CU["Claude<br/>usage file"] --> ING
    ING --> RAW[("Raw<br/>archive")]
    ING --> DB[("SQLite")]
    CITY["MTA alerts,<br/>weather"] -->|polls| DB
    SCHED["APScheduler<br/>jobs"] --> MET["Metrics<br/>engine"]
    DB --> MET --> DB
    DB --> SUM["Daily<br/>summary"]
    SUM <--> LLM["Anthropic<br/>API"]
    SUM --> DB
    DB --> REN["Pillow<br/>renderer"]
    REN --> PIX["Pixoo 64"]
    REN --> WEB["LAN pages"]
    DB --> BAK[("Nightly<br/>backups")]
```

One FastAPI process (`app/main.py`, port 8080) runs everything, kept up on the Mac by a launchd LaunchAgent (`additional/launchd/`). CLIs in `tools/` and their specs in `workflows/` cover rendering, replay, backup and the rest.

## Screens

| Today | Week | Books |
|---|---|---|
| ![Today](docs/images/today.png) | ![Week](docs/images/week.png) | ![Books](docs/images/books.png) |

| Weather | Transit | Month |
|---|---|---|
| ![Weather](docs/images/city-weather.png) | ![Transit](docs/images/city-transit.png) | ![Month](docs/images/month.png) |

Each month opens with an illustrated plate before its calendar:

<img src="docs/images/month-feature.png" alt="Month feature plate" width="256" />

Small wins and a completed week get a short celebration, sent to the panel as a sequence of stills:

| Workout win | Sleep win | Week done |
|---|---|---|
| ![Workout sparkle](docs/images/sparkle-workout.gif) | ![Sleep sparkle](docs/images/sparkle-sleep.gif) | ![Week party](docs/images/party.gif) |

## Design notes

- The weekly target is five workouts, shown as five planets. Weeks before December 7, 2026 keep their target of three.
- Every page sits on one ground color for the weekday, with words drawn directly on it.
- Month features are stored through December 2027.
- The Books screen is off the panel until January 2027.

## The lamp on the bookshelf

The lamp's colour is a score of how much I have to give today, from ten things the watch already records. Most of the weight is last night: hours asleep against bands I set (too much sleep costs what too little does) and my heart rate while asleep against my own last four weeks. The rest is the nights before, how late I fell asleep, sleep stages, HRV, resting heart rate, training load, steps and daylight. Green is a good day, gold a middling one, red a day to go easy. The maths, with proofs that the score can never leave its range, is in [`additional/bandwidth-index.pdf`](additional/bandwidth-index.pdf).

![The two heaviest terms as a surface: hours asleep by sleeping heart rate, in the lamp's colours](docs/images/bandwidth-surface.png)

The plant on the shelf above it shoots up with the workout streak: full height and in bloom after two weeks, then vines and flowers over the shelves, wholly overgrown after about a quarter of a year.

## Stack

`Python 3.12` · `FastAPI` · `SQLite` · `APScheduler` · `httpx` · `Pillow` · `pytest` · `ruff` · `Anthropic API` · `uv`

## Run locally

```bash
uv sync
uv run fastapi dev app/main.py --port 8080
uv run pytest
```

The service currently runs on my MacBook, so the panel updates only while that machine is on.
