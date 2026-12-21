# Life Dashboard

A wall-mounted LED panel that shows my sleep, workouts, reading, weather, and transit delays as pixel art. It runs on a Divoom Pixoo 64 over the local network and is my first hardware project.

<img width="518" height="461" alt="Screenshot 2026-11-17 at 8 39 08 PM" src="https://github.com/user-attachments/assets/a5c278c3-2d64-43c4-97de-6e8ecdff1ee7" />

## What it shows

- Sleep and workout data from Apple Health, sent by the Health Auto Export app to a REST endpoint.
- Delays on the bus and train lines I use, from MTA alerts.
- Reading progress for the year, from my public Goodreads `read` shelf.
- Daily weather.
- A monthly feature that summarizes one aspect of the collected data.

![The five rotation screens: Today, Weather, Week, Month, Books](docs/images/rotation.png)

## Architecture

```mermaid
flowchart LR
    HAE[Health Auto Export on iPhone] -->|POST /ingest/health| ING[Ingest and dedupe]
    GR[Goodreads read shelf] -->|daily poll| ING
    CU[Claude usage file] --> ING
    ING --> RAW[(data/raw archive)]
    ING --> DB[(SQLite data/life.db)]
    CITY[MTA alerts, Open-Meteo, NWS] -->|polls| DB
    SCHED[APScheduler jobs] --> MET[Metrics engine]
    DB --> MET --> DB
    DB --> SUM[Daily summary and month feature]
    SUM <--> LLM[Anthropic API]
    SUM --> DB
    DB --> REN[Pillow renderer, 64x64 frames]
    REN --> PIX[Pixoo 64 on the LAN]
    REN --> WEB[LAN pages: status, preview, pixoo, workouts]
    DB --> BAK[(Nightly backups)]
```

One FastAPI process (`app/main.py`, port 8080) runs everything, kept up on the Mac by a launchd LaunchAgent (`additional/launchd/`). CLIs in `tools/` and their specs in `workflows/` cover rendering, replay, backup and the rest.

## Screens

| Today | Week | Books |
|---|---|---|
| ![Today](docs/images/today.png) | ![Week](docs/images/week.png) | ![Books](docs/images/books.png) |

| Weather | Transit | Month |
|---|---|---|
| ![Weather](docs/images/city-weather.png) | ![Transit](docs/images/city-transit.png) | ![Month](docs/images/month.png) |

Small wins and a completed week get a short celebration, sent to the panel as a sequence of stills:

| Workout win | Sleep win | Week done |
|---|---|---|
| ![Workout sparkle](docs/images/sparkle-workout.gif) | ![Sleep sparkle](docs/images/sparkle-sleep.gif) | ![Week party](docs/images/party.gif) |

## The lamp on the bookshelf

The lamp's colour is a score of how much I have to give today, from ten things the watch already records. Most of the weight is last night: hours asleep against bands I set (too much sleep costs what too little does) and my heart rate while asleep against my own last four weeks. The rest is the nights before, how late I fell asleep, sleep stages, HRV, resting heart rate, training load, steps and daylight. Green is a good day, gold a middling one, red a day to go easy. The maths, with proofs that the score can never leave its range, is in [`additional/bandwidth-index.pdf`](additional/bandwidth-index.pdf).

![The two heaviest terms as a surface: hours asleep by sleeping heart rate, in the lamp's colours](docs/images/bandwidth.png)

The plant on the shelf above it grows a little every week the workout streak continues.

## Stack

`Python 3.12` · `FastAPI` · `SQLite` · `APScheduler` · `httpx` · `Pillow` · `pytest` · `ruff` · `Anthropic API` · `uv`

## Run locally

```bash
uv sync
uv run fastapi dev app/main.py --port 8080
uv run pytest
```

The service currently runs on my MacBook, so the panel updates only while that machine is on.
