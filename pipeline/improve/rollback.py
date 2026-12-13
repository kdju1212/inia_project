"""2주 전 자동 변경 평가와 롤백. SPEC 8 — 5단계.

변경 후 14일 이상 지난 'change' 이력마다, 변경 전 14일과 변경 후 14일에 만든 에피소드의
롱폼 하루 평균 조회수를 비교한다. rules.yaml improve.rollback_if_drop 이상 떨어졌으면
그 키만 이전 값으로 되돌린다 (다른 변경으로 이미 값이 바뀌었으면 건드리지 않는다).
양쪽 모두 에피소드가 3개 이상일 때만 판단한다.

    python -m pipeline.improve.rollback [--dry-run] [--mock]
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import typer

from pipeline.core.db import init_db
from pipeline.core.settings import Settings, load_settings
from pipeline.improve.allowed_keys import get_value
from pipeline.improve.config_io import apply_changes, load_config_doc
from pipeline.improve.metrics import MIN_SAMPLES, episode_scores, mean

logger = logging.getLogger(__name__)

EVALUATE_AFTER_DAYS = 14
GIVE_UP_AFTER_DAYS = 42  # 이만큼 지나도 샘플이 모자라면 평가를 포기하고 닫는다


@dataclass
class RollbackDecision:
    history_id: int
    key: str
    old: object
    new: object
    before_avg: float | None
    after_avg: float | None
    drop: float | None
    action: str  # rollback / keep / wait / skip
    note: str


def _history_date(ts: str) -> date:
    return datetime.fromisoformat(ts).date()


def evaluate(settings: Settings, conn: sqlite3.Connection, today: date) -> list[RollbackDecision]:
    threshold = float((settings.rules.get("improve") or {}).get("rollback_if_drop", 0.25))
    doc = load_config_doc(settings.repo_root / "config.yaml")
    rows = conn.execute(
        "SELECT id, ts, key, old_value, new_value FROM config_history "
        "WHERE kind = 'change' AND evaluated_at IS NULL AND rolled_back = 0 ORDER BY id"
    ).fetchall()
    decisions: list[RollbackDecision] = []
    for history_id, ts, key, old_json, new_json in rows:
        changed = _history_date(ts)
        old, new = json.loads(old_json), json.loads(new_json)
        age = (today - changed).days
        if age < EVALUATE_AFTER_DAYS:
            continue
        window = timedelta(days=EVALUATE_AFTER_DAYS)
        before = [s.long_views_per_day for s in episode_scores(settings, conn, changed - window, changed - timedelta(days=1))
                  if s.long_views_per_day is not None]
        after = [s.long_views_per_day for s in episode_scores(settings, conn, changed, changed + window)
                 if s.long_views_per_day is not None]
        if len(before) < MIN_SAMPLES or len(after) < MIN_SAMPLES:
            action = "skip" if age >= GIVE_UP_AFTER_DAYS else "wait"
            decisions.append(RollbackDecision(history_id, key, old, new, mean(before), mean(after), None, action,
                                              f"샘플 부족 (전 {len(before)}개, 후 {len(after)}개)"))
            continue
        before_avg, after_avg = mean(before), mean(after)
        drop = 1 - after_avg / before_avg if before_avg else None  # type: ignore[operator]
        _, current = get_value(doc, key)
        if drop is not None and drop >= threshold:
            if current == new:
                action, note = "rollback", f"하락 {drop:.0%} ≥ {threshold:.0%}"
            else:
                action, note = "keep", f"하락 {drop:.0%}지만 이미 다른 값({current})으로 바뀌어 유지"
        else:
            action, note = "keep", f"변화 {-(drop or 0):+.0%} (기준 -{threshold:.0%})"
        decisions.append(RollbackDecision(history_id, key, old, new, before_avg, after_avg, drop, action, note))
    return decisions


def apply_rollbacks(settings: Settings, conn: sqlite3.Connection, decisions: list[RollbackDecision]) -> int:
    """평가 결과를 반영한다: 롤백 대상은 config.yaml을 되돌리고, 평가를 마친 이력은 evaluated_at을 채운다."""
    now = datetime.now(timezone.utc).isoformat()
    rollbacks = {d.key: d.old for d in decisions if d.action == "rollback"}
    new_version: str | None = None
    if rollbacks:
        version, new_version = apply_changes(settings.repo_root / "config.yaml", rollbacks)
        logger.info("롤백 반영: %s (config version %d)", ", ".join(rollbacks), version)
    for d in decisions:
        if d.action == "wait":
            continue
        conn.execute("UPDATE config_history SET evaluated_at = ?, rolled_back = ? WHERE id = ?",
                     (now, int(d.action == "rollback"), d.history_id))
        if d.action == "rollback":
            conn.execute(
                "INSERT INTO config_history (ts, version, key, old_value, new_value, reason, kind, config_version) "
                "VALUES (?, (SELECT COALESCE(MAX(version), 0) FROM config_history) + 1, ?, ?, ?, ?, 'rollback', ?)",
                (now, d.key, json.dumps(d.new), json.dumps(d.old), f"롤백: 이력 #{d.history_id} {d.note}", new_version),
            )
    conn.commit()
    return len(rollbacks)


def format_decisions(decisions: list[RollbackDecision]) -> list[str]:
    labels = {"rollback": "롤백", "keep": "유지", "wait": "대기", "skip": "평가 포기"}
    return [f"  [{labels[d.action]}] {d.key}: {d.old} → {d.new} ({d.note})" for d in decisions]


def run(settings: Settings, today: date | None = None, dry_run: bool = False) -> list[RollbackDecision]:
    today = today or date.today()
    conn = init_db(settings.db_path)
    try:
        decisions = evaluate(settings, conn, today)
        if not dry_run:
            apply_rollbacks(settings, conn, decisions)
    finally:
        conn.close()
    for line in format_decisions(decisions) or ["  평가할 변경 없음"]:
        logger.info("%s", line)
    return decisions


app = typer.Typer(add_completion=False, help="2주 전 자동 변경을 평가해 성과가 떨어졌으면 되돌린다.")


@app.command()
def main(
    dry_run: bool = typer.Option(False, "--dry-run", help="평가만 하고 config.yaml/DB는 바꾸지 않음"),
    mock: bool = typer.Option(False, "--mock", help="외부 API를 목으로 대체 (이 명령은 외부 API를 쓰지 않음)"),
) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = load_settings()
    settings.mock_all = settings.mock_all or mock
    run(settings, dry_run=dry_run)


if __name__ == "__main__":
    app()
