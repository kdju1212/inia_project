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

CREATE TABLE IF NOT EXISTS config_snapshots (
    version TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    config_json TEXT NOT NULL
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


# 기존 DB에 나중에 추가된 컬럼 (테이블, 컬럼, 정의). init_db가 없으면 ALTER TABLE로 붙인다.
MIGRATIONS: list[tuple[str, str, str]] = [
    ("metrics_daily", "kind", "TEXT"),                      # long / short
    ("metrics_daily", "publish_date", "TEXT"),              # 공개(예정)일, 판단 가능 여부 계산용
    ("config_history", "kind", "TEXT NOT NULL DEFAULT 'change'"),  # change / rollback
    ("config_history", "config_version", "TEXT"),           # 변경 직후 config.yaml 해시
    ("config_history", "evaluated_at", "TEXT"),             # 2주 뒤 롤백 평가를 마친 시각
    ("config_history", "rolled_back", "INTEGER NOT NULL DEFAULT 0"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, definition in MIGRATIONS:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()
    return conn


def save_config_snapshot(conn: sqlite3.Connection, version: str, config: dict) -> None:
    """config_version(해시)별 설정 내용을 남긴다. 주간 집계에서 '어떤 설정으로 만든 영상인지' 풀어 볼 때 쓴다."""
    import json
    from datetime import datetime, timezone

    conn.execute(
        "INSERT OR IGNORE INTO config_snapshots (version, ts, config_json) VALUES (?, ?, ?)",
        (version, datetime.now(timezone.utc).isoformat(), json.dumps(config, ensure_ascii=False, sort_keys=True)),
    )
    conn.commit()
