"""비용 기록(SQLite costs 표)을 실행이 끝나도 남도록 JSONL 파일에 쌓고, 웹 사용량 표를 계산한다.

GitHub Actions는 실행마다 DB가 새로 생기므로, 워크플로가 usage-log 브랜치의 costs.jsonl에 이번 실행분을
덧붙여 한 달 누적을 낸다.
사용법: python scripts/usage_log.py append <costs.jsonl> [--db data/app.db]
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger("usage_log")

FIELDS = ("ts", "episode_id", "stage", "provider", "model", "unit", "quantity", "usd")
TOKEN_UNITS = {"input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens"}


def export_costs(db_path: Path) -> list[dict]:
    if not db_path.exists():
        return []
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(f"SELECT {', '.join(FIELDS)} FROM costs ORDER BY id").fetchall()
    return [dict(zip(FIELDS, row)) for row in rows]


def row_key(row: dict) -> tuple:
    return tuple(row.get(f) for f in FIELDS)


def load_history(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def append_history(path: Path, rows: Iterable[dict]) -> int:
    """이미 있는 행(모든 값이 같은 행)은 건너뛰고 새 행만 덧붙인다. 덧붙인 개수를 돌려준다."""
    seen = {row_key(r) for r in load_history(path)}
    new = [r for r in rows if row_key(r) not in seen]
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for row in new:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(new)


@dataclass
class UsageLine:
    service: str
    label: str
    period: str  # month | day | total
    unit: str
    used: float
    limit: float | None
    source: str  # "조회"(서비스가 알려 준 값) | "추정"(파이프라인 기록 합계)
    resets_at: str | None = None

    @property
    def remaining(self) -> float | None:
        return None if self.limit is None else max(self.limit - self.used, 0.0)


def _amount(row: dict, unit: str) -> float:
    if unit == "usd":
        return float(row.get("usd") or 0)
    if unit == "tokens":
        return float(row.get("quantity") or 0) if row.get("unit") in TOKEN_UNITS else 0.0
    return float(row.get("quantity") or 0) if row.get("unit") == unit else 0.0


def _in_period(ts: str, period: str, now: datetime) -> bool:
    if period == "month":
        return ts.startswith(now.strftime("%Y-%m"))
    if period == "day":
        return ts.startswith(now.strftime("%Y-%m-%d"))
    return True


def summarize(history: list[dict], free_tiers: dict[str, dict], live: Iterable[Any] = (),
              now: datetime | None = None) -> list[UsageLine]:
    """free_tiers(data/pricing.yaml)에 적은 서비스마다 이번 기간 사용량과 남은 양을 낸다.
    서비스가 직접 알려 준 값(live)이 있으면 그 값을 쓴다."""
    now = now or datetime.now(timezone.utc)
    live_by_service = {q.service: q for q in live}
    lines: list[UsageLine] = []
    for service, tier in free_tiers.items():
        unit = str(tier.get("unit", "chars"))
        period = str(tier.get("period", "month"))
        label = str(tier.get("label", service))
        quota = live_by_service.get(service)
        if quota is not None:
            lines.append(UsageLine(service, label, period, quota.unit, quota.used, quota.limit, "조회", quota.resets_at))
            continue
        used = sum(_amount(r, unit) for r in history
                   if r.get("provider") == service and _in_period(str(r.get("ts", "")), period, now))
        limit = tier.get("limit")
        lines.append(UsageLine(service, label, period, unit, used, float(limit) if limit is not None else None, "추정"))
    return lines


def episode_usage(history: list[dict], episode_id: str) -> list[dict]:
    """이번 영상의 서비스별 사용량: (provider, model, unit)마다 수량과 금액 합계."""
    totals: dict[tuple, dict] = {}
    for row in history:
        if row.get("episode_id") != episode_id:
            continue
        key = (row.get("provider"), row.get("model"), row.get("unit"))
        entry = totals.setdefault(key, {"provider": key[0], "model": key[1], "unit": key[2], "quantity": 0.0, "usd": 0.0})
        entry["quantity"] += float(row.get("quantity") or 0)
        entry["usd"] += float(row.get("usd") or 0)
    return sorted(totals.values(), key=lambda e: (str(e["provider"]), str(e["unit"])))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    append = sub.add_parser("append", help="이번 실행의 비용 기록을 누적 파일에 덧붙인다")
    append.add_argument("history", type=Path)
    append.add_argument("--db", type=Path, default=Path("data/app.db"))
    args = parser.parse_args(argv)
    added = append_history(args.history, export_costs(args.db))
    logger.info("사용량 기록 %d줄 추가 → %s", added, args.history)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    main()
