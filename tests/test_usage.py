"""웹 사용량 표: 누적 기록, 남은 양 계산, 서비스 조회 (실제 API 호출 없음)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pipeline.clients.quota import LiveQuota, elevenlabs_quota, fetch_live_quotas, tavily_quota
from scripts.build_site import build, usage_section
from scripts.usage_log import append_history, episode_usage, export_costs, load_history, main, summarize

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
TIERS = {
    "google_tts": {"label": "구글 음성", "unit": "chars", "period": "month", "limit": 1_000_000},
    "groq": {"label": "Groq", "unit": "tokens", "period": "day", "limit": 200_000},
    "replicate": {"label": "Replicate", "unit": "usd", "period": "total", "limit": 9.0},
    "elevenlabs": {"label": "ElevenLabs", "unit": "chars", "period": "month", "limit": 10_000},
}


def _row(ts, provider, unit, quantity, usd=0.0, episode="ep1", model="m"):
    return {"ts": ts, "episode_id": episode, "stage": "s", "provider": provider, "model": model,
            "unit": unit, "quantity": quantity, "usd": usd}


HISTORY = [
    _row("2026-11-30T10:00:00", "google_tts", "chars", 500_000),          # 지난달: 빠짐
    _row("2026-12-01T10:00:00", "google_tts", "chars", 7_000),
    _row("2026-12-16T09:00:00", "google_tts", "chars", 8_000, episode="ep2"),
    _row("2026-12-15T09:00:00", "groq", "input_tokens", 50_000),           # 어제: 빠짐
    _row("2026-12-16T09:00:00", "groq", "input_tokens", 30_000, episode="ep2"),
    _row("2026-12-16T09:00:00", "groq", "output_tokens", 5_000, episode="ep2"),
    _row("2026-11-01T09:00:00", "replicate", "images", 9, usd=0.027),     # 전체 기간: 포함
    _row("2026-12-16T09:00:00", "replicate", "images", 9, usd=0.027, episode="ep2"),
]


def test_summarize_counts_each_period_and_remaining():
    lines = {line.service: line for line in summarize(HISTORY, TIERS, now=NOW)}
    assert lines["google_tts"].used == 15_000 and lines["google_tts"].remaining == 985_000
    assert lines["groq"].used == 35_000 and lines["groq"].remaining == 165_000
    assert lines["replicate"].used == pytest.approx(0.054)
    assert lines["replicate"].remaining == pytest.approx(8.946)
    assert lines["elevenlabs"].used == 0 and lines["elevenlabs"].source == "추정"


def test_live_quota_overrides_estimate():
    live = [LiveQuota("elevenlabs", used=9_000, limit=10_000, unit="chars", resets_at="2027-01-05")]
    line = {x.service: x for x in summarize(HISTORY, TIERS, live, now=NOW)}["elevenlabs"]
    assert (line.used, line.remaining, line.source, line.resets_at) == (9_000, 1_000, "조회", "2027-01-05")


def test_append_history_skips_rows_already_saved(tmp_path: Path):
    path = tmp_path / "usage" / "costs.jsonl"
    assert append_history(path, HISTORY[:3]) == 3
    assert append_history(path, HISTORY[:5]) == 2  # 앞 3줄은 이미 있음
    assert load_history(path) == HISTORY[:5]


def test_export_from_db_and_cli(tmp_path: Path):
    from pipeline.core.db import init_db

    db = tmp_path / "app.db"
    conn = init_db(db)
    conn.execute("INSERT INTO costs (ts, episode_id, stage, provider, model, unit, quantity, usd) "
                 "VALUES ('2026-12-16T09:00:00', 'ep2', 's05_tts', 'google_tts', 'chirp3-hd', 'chars', 7000, 0)")
    conn.commit()
    conn.close()
    assert export_costs(db)[0]["provider"] == "google_tts"
    assert export_costs(tmp_path / "missing.db") == []
    history = tmp_path / "costs.jsonl"
    main(["append", str(history), "--db", str(db)])
    main(["append", str(history), "--db", str(db)])
    assert len(load_history(history)) == 1


def test_episode_usage_groups_by_service():
    rows = episode_usage(HISTORY, "ep2")
    by = {(r["provider"], r["unit"]): r for r in rows}
    assert by[("google_tts", "chars")]["quantity"] == 8_000
    assert by[("replicate", "images")]["usd"] == pytest.approx(0.027)
    assert all(r["provider"] != "x" for r in rows) and len(rows) == 4


def test_usage_section_html(tmp_path: Path):
    lines = summarize(HISTORY, TIERS, now=NOW)
    html = usage_section(lines, episode_usage(HISTORY, "ep2"))
    assert "남은 무료 사용량" in html and "이번 영상 사용량" in html
    assert "985,000 자" in html and "$8.946" in html and "<meter" in html
    assert usage_section([], []) == ""


def test_build_site_includes_usage_when_given(tmp_path: Path):
    ep = tmp_path / "episodes" / "ep2"
    ep.mkdir(parents=True)
    (ep / "episode.json").write_text(json.dumps({"title": "T", "job_title": "x"}), encoding="utf-8")
    index = build(tmp_path / "_site", tmp_path / "episodes",
                  usage=lambda episode_id: usage_section(summarize(HISTORY, TIERS, now=NOW), episode_usage(HISTORY, episode_id)))
    assert "남은 무료 사용량" in index.read_text(encoding="utf-8")


# ---------- 서비스 조회 클라이언트 ----------


class _Resp:
    def __init__(self, payload: dict, status: int = 200, text: str = ""):
        self.status_code = status
        self._payload = payload
        self.text = text or json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class _Session:
    def __init__(self, responses: dict[str, _Resp]):
        self.responses = responses
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        return self.responses[url]


def test_elevenlabs_quota_reads_subscription():
    session = _Session({"https://api.elevenlabs.io/v1/user/subscription": _Resp(
        {"character_count": 2_500, "character_limit": 10_000, "next_character_count_reset_unix": 1_798_675_200})})
    quota = elevenlabs_quota("e-key", session)
    assert (quota.used, quota.limit, quota.remaining) == (2_500, 10_000, 7_500)
    assert quota.resets_at == "2026-12-31"
    assert session.calls[0][1] == {"xi-api-key": "e-key"}


def test_tavily_quota_prefers_key_limit_then_plan_limit():
    url = "https://api.tavily.com/usage"
    quota = tavily_quota("t", _Session({url: _Resp({"key": {"usage": 30, "limit": 1000}})}))
    assert (quota.used, quota.limit) == (30, 1000)
    quota = tavily_quota("t", _Session({url: _Resp({"key": {"usage": 30, "limit": None},
                                                    "account": {"plan_usage": 40, "plan_limit": 1000}})}))
    assert (quota.used, quota.limit) == (40, 1000)


def test_fetch_live_quotas_skips_failures_and_mock(caplog):
    session = _Session({
        "https://api.elevenlabs.io/v1/user/subscription": _Resp({}, status=401, text="missing_permissions e-secret"),
        "https://api.tavily.com/usage": _Resp({"key": {"usage": 1, "limit": 1000}}),
    })
    quotas = fetch_live_quotas({"ELEVENLABS_API_KEY": "e-secret", "TAVILY_API_KEY": "t"}, session)
    assert [q.service for q in quotas] == ["tavily"]
    assert "e-secret" not in caplog.text
    assert fetch_live_quotas({"MOCK": "1", "TAVILY_API_KEY": "t"}, session) == []


def test_groq_usage_is_recorded_under_groq(tmp_path: Path):
    from pipeline.clients.llm import LLMUsage
    from pipeline.core.costs import CostRecorder
    from pipeline.core.db import init_db

    (tmp_path / "pricing.yaml").write_text("{}", encoding="utf-8")
    conn = init_db(tmp_path / "app.db")
    CostRecorder(conn, tmp_path / "pricing.yaml", "ep", "s03").record_llm(
        LLMUsage(model="openai/gpt-oss-120b", input_tokens=10, output_tokens=5, provider="groq"))
    providers = {r[0] for r in conn.execute("SELECT provider FROM costs")}
    conn.close()
    assert providers == {"groq"}
