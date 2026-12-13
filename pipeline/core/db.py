from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS costs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    episode_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT,
    unit TEXT NOT NULL,
    quantity REAL NOT NULL,
    usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    video_id TEXT NOT NULL,
    episode_id TEXT,
    config_version TEXT,
    date TEXT NOT NULL,
    views INTEGER,
    estimated_minutes_watched REAL,
    average_view_duration REAL,
    average_view_percentage REAL,
    subscribers_gained INTEGER,
    likes INTEGER,
    comments INTEGER,
    judgeable INTEGER NOT NULL DEFAULT 0,
    UNIQUE(video_id, date)
);

CREATE TABLE IF NOT EXISTS metrics_retention (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    elapsed_video_time_ratio REAL NOT NULL,
    audience_watch_ratio REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics_traffic (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    traffic_source_type TEXT NOT NULL,
    traffic_source_detail TEXT,
    views INTEGER
);

CREATE TABLE IF NOT EXISTS config_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    version INTEGER NOT NULL,
    key TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    episode_id TEXT,
    status TEXT NOT NULL,
    options TEXT,
    error TEXT
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(db_path)


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
