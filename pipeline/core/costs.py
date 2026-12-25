from __future__ import annotations

import sqlite3
from dataclasses import dataclass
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
        input_rate = model_pricing.get("input_per_mtok_usd", 0)
        if unit == "cache_write_tokens":
            # 5분 캐시 쓰기는 입력 단가의 1.25배 (pricing.yaml에 따로 적으면 그 값을 쓴다)
            return quantity / 1_000_000 * model_pricing.get("cache_write_per_mtok_usd", input_rate * 1.25)
        if unit == "cache_read_tokens":
            return quantity / 1_000_000 * model_pricing.get("cache_read_per_mtok_usd", input_rate * 0.1)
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

    if provider == "google_tts":
        model_pricing = (provider_pricing.get(model) or {}) if model else {}
        if unit == "chars":
            return quantity / 1_000_000 * model_pricing.get("per_1m_chars_usd", 0)
        return 0.0

    if provider in ("replicate", "cloudflare"):
        model_pricing = (provider_pricing.get(model) or {}) if model else {}
        if unit == "images":
            return quantity * model_pricing.get("per_image_usd", 0)
        if unit.startswith("video_seconds"):
            # 영상 길이(초) 단위. "video_seconds_768p"처럼 해상도가 붙으면 per_second_usd_768p 단가를 쓴다
            suffix = unit[len("video_seconds"):].lstrip("_")
            key = f"per_second_usd_{suffix}" if suffix else "per_second_usd"
            return quantity * model_pricing.get(key, model_pricing.get("per_second_usd", 0))
        return 0.0

    if provider == "tavily":
        if unit == "searches":
            return quantity * provider_pricing.get("per_search_usd", 0)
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


@dataclass
class CostRecorder:
    """단계 하나에서 쓰는 비용 기록기. enabled=False(목 클라이언트)면 아무것도 기록하지 않는다.
    목 호출이 pricing.yaml의 실제 단가로 계산되어 예산을 잡아먹는 일을 막는다."""

    conn: sqlite3.Connection
    pricing_path: Path
    episode_id: str
    stage: str
    enabled: bool = True

    def record(self, provider: str, model: str | None, unit: str, quantity: float) -> float:
        if not self.enabled or quantity <= 0:
            return 0.0
        return log_cost(
            self.conn, self.pricing_path, self.episode_id, self.stage, provider, model, unit, quantity
        )

    def record_llm(self, usage: object | None) -> float:
        """clients.llm.LLMUsage를 받아 입력/출력 토큰과 웹 검색 횟수를 기록한다."""
        if usage is None:
            return 0.0
        model = getattr(usage, "model", None)
        provider = str(getattr(usage, "provider", "") or "anthropic")
        return (
            self.record(provider, model, "input_tokens", getattr(usage, "input_tokens", 0))
            + self.record(provider, model, "output_tokens", getattr(usage, "output_tokens", 0))
            + self.record(provider, model, "cache_write_tokens", getattr(usage, "cache_write_tokens", 0))
            + self.record(provider, model, "cache_read_tokens", getattr(usage, "cache_read_tokens", 0))
            + self.record(provider, None, "searches", getattr(usage, "searches", 0))
        )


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
