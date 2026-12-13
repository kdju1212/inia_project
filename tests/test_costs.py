from pathlib import Path

import pytest
import yaml

from pipeline.core.db import init_db
from pipeline.core.costs import BudgetExceeded, check_budget, log_cost, today_total

PRICING = {
    "anthropic": {
        "claude-sonnet-5-5": {
            "input_per_mtok_usd": 3.0,
            "output_per_mtok_usd": 15.0,
        },
        "web_search": {"per_search_usd": 0.01},
    },
    "gemini": {
        "gemini-3.1-flash-lite-image": {"per_image_usd": 0.02},
    },
    "elevenlabs": {"per_1k_chars_usd": 0.1},
}


@pytest.fixture()
def conn_and_pricing(tmp_path: Path):
    conn = init_db(tmp_path / "app.db")
    pricing_path = tmp_path / "pricing.yaml"
    pricing_path.write_text(yaml.safe_dump(PRICING), encoding="utf-8")
    yield conn, pricing_path
    conn.close()


def test_log_cost_computes_usd_for_input_tokens(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    usd = log_cost(
        conn, pricing_path, "ep1", "s02_research", "anthropic",
        "claude-sonnet-5-5", "input_tokens", 1_000_000,
    )
    assert usd == pytest.approx(3.0)


def test_log_cost_computes_usd_for_images(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    usd = log_cost(
        conn, pricing_path, "ep1", "s06_images", "gemini",
        "gemini-3.1-flash-lite-image", "images", 5,
    )
    assert usd == pytest.approx(0.1)


def test_log_cost_unknown_model_returns_zero(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    usd = log_cost(
        conn, pricing_path, "ep1", "s06_images", "gemini",
        "unknown-model", "images", 5,
    )
    assert usd == 0.0


def test_today_total_sums_same_day_costs(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    log_cost(conn, pricing_path, "ep1", "s05_tts", "elevenlabs", None, "chars", 2000)
    log_cost(conn, pricing_path, "ep1", "s06_images", "gemini", "gemini-3.1-flash-lite-image", "images", 10)
    assert today_total(conn) == pytest.approx(0.4)


def test_check_budget_raises_when_exceeded(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    log_cost(conn, pricing_path, "ep1", "s05_tts", "elevenlabs", None, "chars", 200_000)
    with pytest.raises(BudgetExceeded):
        check_budget(conn, daily_usd_limit=10)


def test_check_budget_passes_when_within_limit(conn_and_pricing):
    conn, pricing_path = conn_and_pricing
    log_cost(conn, pricing_path, "ep1", "s05_tts", "elevenlabs", None, "chars", 1000)
    check_budget(conn, daily_usd_limit=10)
