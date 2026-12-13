from pathlib import Path

from pipeline.core.db import init_db

EXPECTED_TABLES = {
    "costs",
    "metrics_daily",
    "metrics_retention",
    "metrics_traffic",
    "config_history",
    "runs",
}


def test_init_db_creates_all_tables(tmp_path: Path):
    conn = init_db(tmp_path / "app.db")
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert EXPECTED_TABLES.issubset(tables)
    finally:
        conn.close()


def test_init_db_is_idempotent(tmp_path: Path):
    db_path = tmp_path / "app.db"
    init_db(db_path).close()
    conn = init_db(db_path)  # 두 번째 호출도 에러 없이 통과해야 한다
    conn.close()
