"""SQLite-Datenbank für den Aufzugsstatus-Service.

Ein einheitliches Schema für alle Quellen (DB FaSta, brokenlifts, spätere
Verbund-Scraper). WAL-Modus, damit Poller, API und MCP-Server parallel
lesen/schreiben können.
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "aufzugsstatus.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lifts (
    id TEXT PRIMARY KEY,              -- z.B. "fasta:10499201" oder "brokenlifts:..."
    source TEXT NOT NULL,             -- fasta | brokenlifts | ...
    source_id TEXT NOT NULL,          -- Original-ID der Quelle (equipmentnumber etc.)
    type TEXT NOT NULL DEFAULT 'ELEVATOR',  -- ELEVATOR | ESCALATOR
    station_number INTEGER,           -- DB-Bahnhofsnummer (falls bekannt)
    station_name TEXT,                -- Bahnhofsname (falls bekannt)
    description TEXT,                 -- Lage, z.B. "zu Gleis 4/5"
    lat REAL,
    lon REAL,
    operator TEXT,                    -- DB InfraGO, BVG, S-Bahn Berlin, ...
    state TEXT NOT NULL DEFAULT 'UNKNOWN',   -- ACTIVE | INACTIVE | UNKNOWN
    state_explanation TEXT,
    state_since TEXT,                 -- ISO-Zeitstempel des letzten Statuswechsels
    last_seen TEXT NOT NULL,          -- letzter Poll, bei dem die Anlage geliefert wurde
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lifts_station ON lifts(station_number);
CREATE INDEX IF NOT EXISTS idx_lifts_state ON lifts(state);
CREATE INDEX IF NOT EXISTS idx_lifts_station_name ON lifts(station_name);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lift_id TEXT NOT NULL REFERENCES lifts(id),
    event TEXT NOT NULL,              -- disrupted | restored | new | vanished
    old_state TEXT,
    new_state TEXT,
    explanation TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_lift ON events(lift_id, created_at);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);

CREATE TABLE IF NOT EXISTS stations (
    station_number INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    lat REAL,
    lon REAL
);
CREATE INDEX IF NOT EXISTS idx_stations_name ON stations(name);

CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lift_id TEXT,                     -- konkrete Anlage ODER
    station_number INTEGER,           -- ganzer Bahnhof (eins von beiden setzen)
    channel TEXT NOT NULL,            -- ntfy | webhook | email
    target TEXT NOT NULL,             -- ntfy-Topic, Webhook-URL oder E-Mail-Adresse
    events TEXT NOT NULL DEFAULT 'disrupted,restored',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db() -> None:
    with connect() as con:
        con.executescript(SCHEMA)


@contextmanager
def db():
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


if __name__ == "__main__":
    init_db()
    print(f"DB initialisiert: {DB_PATH}")
