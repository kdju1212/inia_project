from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import yaml


class BudgetExceeded(Exception):
    def __init__(self, spent: float, limit: float):
        super().__init__(f"일일 예산 초과: ${spent:.4f} / ${limit:.2f}")
        self.spent = spent
        self.limit = limit


def _load_pricing(pricing_path: Path) -> dict:
    return yaml.safe_load(pricing_path.read_text(encoding="utf-8")) or {}


def _compute_usd(pricing: dict, provider: str, model: str | None, unit: str, quantity: float) -> float:
    """pricing.yaml 구조(data/pricing.yaml) 기준으로 usd를 계산한다. 값이 0이면 usd도 0."""
    provider_pricing = pricing.get(provider) or {}

    if provider == "anthropic":
        if unit == "searches":
            rate = (provider_pricing.get("web_search") or {}).get("per_search_usd", 0)
            return quantity * rate
        model_pricing = (provider_pricing.get(model) or {}) if model else {}
        if unit == "input_tokens":
            return quantity / 1_000_000 * model_pricing.get("input_per_mtok_usd", 0)
        if unit == "output_tokens":
            return quantity / 1_000_000 * model_pricing.get("output_per_mtok_usd", 0)
        return 0.0

    if provider == "gemini":
        model_pricing = (provider_pricing.get(model) or {}) if model else {}
        if unit == "images":
            return quantity * model_pricing.get("per_image_usd", 0)
        return 0.0

    if provider == "elevenlabs":
        if unit == "chars":
            return quantity / 1000 * provider_pricing.get("per_1k_chars_usd", 0)
        return 0.0

    if provider == "storage":
        if unit == "gb_months":
            return quantity * provider_pricing.get("per_gb_month_usd", 0)
        return 0.0

    return 0.0


def log_cost(
    conn: sqlite3.Connection,
    pricing_path: Path,
    episode_id: str,
    stage: str,
    provider: str,
    model: str | None,
    unit: str,
    quantity: float,
) -> float:
    pricing = _load_pricing(pricing_path)
    usd = _compute_usd(pricing, provider, model, unit, quantity)
    conn.execute(
        "INSERT INTO costs (ts, episode_id, stage, provider, model, unit, quantity, usd) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            datetime.now(timezone.utc).isoformat(),
            episode_id,
            stage,
            provider,
            model,
            unit,
            quantity,
            usd,
        ),
    )
    conn.commit()
    return usd


def today_total(conn: sqlite3.Connection, today: str | None = None) -> float:
    today = today or datetime.now(timezone.utc).date().isoformat()
    row = conn.execute(
        "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE ts LIKE ?",
        (f"{today}%",),
    ).fetchone()
    return float(row[0])


def check_budget(conn: sqlite3.Connection, daily_usd_limit: float) -> None:
    spent = today_total(conn)
    if spent > daily_usd_limit:
        raise BudgetExceeded(spent, daily_usd_limit)
