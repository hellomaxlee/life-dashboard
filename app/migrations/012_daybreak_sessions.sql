-- Daybreak sessions (app/ingest/daybreak.py): what Max's own workout app recorded for a
-- day. One row per home-timezone day that daybreak holds a session for; `done` is
-- daybreak's own finished flag. Ingested data: each pull replaces the rows of the range it
-- covers, the response is archived raw first, and replay rebuilds the table from it.
CREATE TABLE daybreak_sessions (
    day_local TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    done INTEGER NOT NULL CHECK (done IN (0, 1)),
    ended_at_utc TEXT
);
