from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timezone
from pathlib import Path

import pytest

from pipeline.clients.mock.images import MockImageClient
from pipeline.clients.mock.llm import MockLLMClient
from pipeline.clients.mock.telegram import MockTelegramClient
from pipeline.core.costs import log_cost
from pipeline.core.db import init_db
from pipeline.core.episode_io import create_episode_dir, load_episode, save_episode
from pipeline.core.schedule import decide_privacy, eastern_to_utc, first_publish_day
from pipeline.run import LockedError, RunLock, execute
from pipeline.schemas.episode import Episode
from pipeline.stages.s09_upload import next_free_day, short_description, short_title

from conftest import FIXTURES_DIR, ScriptedLLM, edit_fixture

TODAY = date(2026, 12, 13)


# ---------- 규칙 10: 공개 여부 ----------


@pytest.mark.parametrize(
    ("privacy", "allow", "expected"),
    [
        ("private", False, "private"),
        ("private", True, "private"),
        ("public", False, "private"),
        ("public", True, "public"),
        ("PUBLIC", True, "public"),
        ("unlisted", True, "private"),
        ("public", "true", "private"),  # 문자열 "true"는 허용으로 보지 않는다
    ],
)
def test_decide_privacy(privacy, allow, expected):
    assert decide_privacy({"upload": {"privacy": privacy}}, {"allow_public_upload": allow}) == expected


def test_decide_privacy_defaults_to_private():
    assert decide_privacy({}, {}) == "private"


# ---------- 동부시간 → UTC (서머타임 경계) ----------


@pytest.mark.parametrize(
    ("day", "expected_utc"),
    [
        (date(2026, 3, 7), "2026-03-07T23:00:00+00:00"),   # EST (UTC-5)
        (date(2026, 3, 8), "2026-03-08T22:00:00+00:00"),   # 서머타임 시작일, EDT (UTC-4)
        (date(2026, 10, 31), "2026-10-31T22:00:00+00:00"),  # EDT
        (date(2026, 11, 1), "2026-11-01T23:00:00+00:00"),  # 서머타임 종료일, EST
    ],
)
def test_eastern_to_utc_handles_dst(day, expected_utc):
    assert eastern_to_utc(day, time(18, 0)).isoformat() == expected_utc


def test_dst_change_at_2am_boundary():
    assert eastern_to_utc(date(2026, 3, 8), time(1, 30)).isoformat() == "2026-03-08T06:30:00+00:00"
    assert eastern_to_utc(date(2026, 3, 8), time(3, 30)).isoformat() == "2026-03-08T07:30:00+00:00"


def test_first_publish_day_rolls_over_after_publish_time():
    at = time(18, 0)
    # 22:00 UTC = 17:00 EST → 아직 오늘
    assert first_publish_day(datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc), at) == date(2026, 12, 13)
    # 23:30 UTC = 18:30 EST → 내일
    assert first_publish_day(datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc), at) == date(2026, 12, 14)
    # 03:00 UTC 12/14 = 22:00 EST 12/13 → 동부 기준 다음 날인 12/14
    assert first_publish_day(datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc), at) == date(2026, 12, 14)


# ---------- 업로드 보조 함수 ----------


def test_short_description_puts_long_link_first_and_replaces_placeholder():
    text = short_description("Avoid this mistake. Full guide: {LONG_URL}", "https://youtu.be/abc")
    assert text.splitlines()[0] == "Full first-day guide: https://youtu.be/abc"
    assert "{LONG_URL}" not in text and text.endswith("Full guide: https://youtu.be/abc")


def test_short_title_fits_limit():
    assert short_title("Pack these before your first shift.", 70) == "Pack these before your first shift. #shorts"
    long_hook = "word " * 30
    assert len(short_title(long_hook, 70)) <= 70


def test_next_free_day_skips_full_days():
    from collections import Counter

    counts = Counter({("2026-12-14", "short"): 3, ("2026-12-15", "short"): 2})
    assert next_free_day(date(2026, 12, 14), "short", counts, 3) == date(2026, 12, 15)
    assert next_free_day(date(2026, 12, 14), "long", counts, 1) == date(2026, 12, 14)


# ---------- 실행기 E2E ----------


def _clients(**extra: object) -> dict:
    return {"telegram": MockTelegramClient(), **extra}


def _upload_log(episode_dir: Path) -> list[dict]:
    return json.loads((episode_dir / "logs" / "upload_mock.json").read_text(encoding="utf-8"))


def test_full_mock_run_end_to_end(mock_settings, fake_render):
    clients = _clients()
    result = execute(mock_settings, topic="amazon-fc-associate", clients=clients, today=TODAY)

    assert result.status == "done" and result.exit_code == 0
    episode_dir = result.episode_dir
    episode = load_episode(episode_dir)
    assert all(episode.stages[s].status == "done" for s in (
        "s01_topic", "s02_research", "s03_script", "s04_factcheck", "s05_tts", "s06_images",
        "s07_render", "s08_thumbnail", "s09_upload", "s10_report",
    ))
    for name in ("renders/long.mp4", "renders/short_1.mp4", "renders/short_2.mp4", "thumbs/thumbnail.jpg"):
        assert (episode_dir / name).exists(), name

    # 기본 설정은 비공개: 예약 시각 없음, 인스타 건너뜀
    assert episode.uploads["long"]["privacy"] == "private"
    assert episode.uploads["long"]["publish_at"] is None
    assert set(episode.uploads) == {"long", "short_1", "short_2"}
    log = _upload_log(episode_dir)
    assert [r["action"] for r in log] == ["upload_video", "set_thumbnail", "upload_video", "upload_video"]
    assert all(r["privacy"] == "private" for r in log if r["action"] == "upload_video")
    long_url = episode.uploads["long"]["url"]
    assert log[2]["description"].startswith(f"Full first-day guide: {long_url}")
    assert all("{LONG_URL}" not in s.caption for s in episode.shorts)

    report = clients["telegram"].sent[-1]
    assert "일일 리포트" in report and episode.title in report
    assert (episode_dir / "logs" / "report.txt").exists()

    conn = init_db(mock_settings.db_path)
    runs = conn.execute("SELECT status, episode_id FROM runs").fetchall()
    conn.close()
    assert runs == [("done", episode.id)]
    assert not (mock_settings.repo_root / "data" / "run.lock").exists()


def test_public_upload_schedules_long_and_daily_shorts_and_posts_reels(mock_settings, fake_render):
    mock_settings.config["upload"]["privacy"] = "public"
    mock_settings.rules["allow_public_upload"] = True
    result = execute(mock_settings, topic="amazon-fc-associate", clients=_clients(), today=TODAY)
    episode = load_episode(result.episode_dir)

    long_at = datetime.fromisoformat(episode.uploads["long"]["publish_at"].replace("Z", "+00:00"))
    s1 = datetime.fromisoformat(episode.uploads["short_1"]["publish_at"].replace("Z", "+00:00"))
    s2 = datetime.fromisoformat(episode.uploads["short_2"]["publish_at"].replace("Z", "+00:00"))
    assert long_at > datetime.now(timezone.utc)
    assert (s1.date() - long_at.date()).days == 1 and (s2.date() - s1.date()).days == 1
    assert all(r["privacy"] == "private" for r in _upload_log(result.episode_dir) if r["action"] == "upload_video")
    assert {"instagram_short_1", "instagram_short_2"} <= set(episode.uploads)


def test_no_upload_skips_s09(mock_settings, fake_render):
    result = execute(mock_settings, topic="amazon-fc-associate", no_upload=True, clients=_clients(), today=TODAY)
    episode = load_episode(result.episode_dir)
    assert result.status == "done"
    assert "s09_upload" not in episode.stages and episode.uploads == {}
    assert episode.stages["s10_report"].status == "done"


def test_failure_in_s06_then_resume_with_from(mock_settings, fake_render, monkeypatch):
    calls = {"n": 0}
    original = MockImageClient.generate

    def flaky(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("이미지 API 503")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MockImageClient, "generate", flaky)
    mock_settings.config["images"]["use_batch"] = False
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR))
    clients = _clients(llm=llm)

    failed = execute(mock_settings, topic="amazon-fc-associate", clients=clients, today=TODAY)
    assert failed.status == "failed" and failed.exit_code == 1
    episode = load_episode(failed.episode_dir)
    assert episode.stages["s06_images"].status == "failed"
    assert "503" in (episode.stages["s06_images"].error or "")
    alert = clients["telegram"].sent[-1]
    assert "실패 단계: s06_images" in alert
    assert f"python -m pipeline.run --episode episodes/{episode.id} --from s06_images" in alert

    resumed = execute(mock_settings, episode=failed.episode_dir, from_stage="s06_images", clients=clients,
                      today=TODAY)
    assert resumed.status == "done"
    episode = load_episode(failed.episode_dir)
    assert episode.stages["s10_report"].status == "done"
    assert llm.calls["research"] == 1 and llm.calls["script_chapter"] == 9  # 앞 단계는 다시 돌지 않음


def test_budget_exceeded_stops_before_next_stage_and_alerts(mock_settings, fake_render):
    mock_settings.config["budget"]["daily_usd"] = 0.01
    conn = init_db(mock_settings.db_path)
    pricing = mock_settings.pricing_path
    pricing.write_text("elevenlabs:\n  per_1k_chars_usd: 1.0\n", encoding="utf-8")
    log_cost(conn, pricing, "earlier", "s05_tts", "elevenlabs", None, "chars", 20)  # $0.02
    conn.close()

    clients = _clients()
    result = execute(mock_settings, topic="amazon-fc-associate", clients=clients, today=TODAY)
    assert result.status == "budget_exceeded" and result.exit_code == 3
    assert not list(mock_settings.repo_root.glob("episodes/*"))  # 주제 선택 전에 멈춤
    alert = clients["telegram"].sent[-1]
    assert "예산 초과" in alert and "$0.0200" in alert and "s01_topic 시작 전" in alert


def test_budget_exceeded_mid_run_names_stage_and_resume_command(mock_settings, fake_render):
    mock_settings.config["budget"]["daily_usd"] = 0.01
    mock_settings.pricing_path.write_text("anthropic:\n  m:\n    input_per_mtok_usd: 1000000\n", encoding="utf-8")
    mock_settings.config["models"]["llm"] = "m"

    class PaidLLM(MockLLMClient):
        """목 응답이지만 비용은 실제처럼 기록되는 LLM (mock_providers['llm']=False와 함께 사용)."""

    mock_settings.mock_all = False
    mock_settings.mock_providers = {k: True for k in mock_settings.mock_providers} | {"llm": False}
    clients = _clients(llm=PaidLLM(FIXTURES_DIR))
    result = execute(mock_settings, topic="amazon-fc-associate", clients=clients, today=TODAY)

    assert result.status == "budget_exceeded"
    episode = load_episode(result.episode_dir)
    assert episode.stages["s02_research"].status == "done"
    assert "s03_script" not in episode.stages
    alert = clients["telegram"].sent[-1]
    assert "s03_script 시작 전" in alert and f"--episode episodes/{episode.id} --from s03_script" in alert


def test_held_topic_is_retried_with_new_topics_up_to_daily_limit(mock_settings, fake_render, fixtures_copy):
    def weaken(data: dict) -> None:
        for fact in data["facts"]:
            fact["confidence"] = "low"

    edit_fixture(fixtures_copy, "facts.json", weaken)
    clients = _clients(llm=MockLLMClient(fixtures_copy))
    result = execute(mock_settings, clients=clients, today=TODAY)

    assert result.status == "held" and result.exit_code == 2
    episodes = sorted((mock_settings.repo_root / "episodes").glob("20261213_*"))
    assert len(episodes) == 3  # max_topic_attempts_per_day
    assert len({load_episode(p).topic_slug for p in episodes}) == 3
    holds = [m for m in clients["telegram"].sent if "보류" in m]
    assert len(holds) == 3
    assert "새 주제로 다시 시도" in holds[0] and "더 시도하지 않습니다" in holds[-1]

    again = execute(mock_settings, clients=clients, today=TODAY)
    assert again.status == "held" and "시도 횟수" in clients["telegram"].sent[-1]


def test_only_runs_single_stage(mock_settings, fake_render):
    result = execute(mock_settings, topic="amazon-fc-associate", only="s01_topic", clients=_clients(), today=TODAY)
    episode = load_episode(result.episode_dir)
    assert list(episode.stages) == ["s01_topic"]

    execute(mock_settings, episode=result.episode_dir, only="s02_research", clients=_clients(), today=TODAY)
    assert list(load_episode(result.episode_dir).stages) == ["s01_topic", "s02_research"]


def test_unknown_stage_name_is_rejected(mock_settings):
    with pytest.raises(ValueError):
        execute(mock_settings, from_stage="s99_nope", clients=_clients())


# ---------- 락 ----------


def test_lock_blocks_concurrent_run_and_recovers_stale_lock(tmp_path):
    lock_path = tmp_path / "run.lock"
    with RunLock(lock_path):
        assert lock_path.read_text() == str(os.getpid())
        with pytest.raises(LockedError):
            with RunLock(lock_path):
                pass
    assert not lock_path.exists()

    lock_path.write_text("999999999")  # 존재하지 않는 프로세스
    with RunLock(lock_path):
        assert lock_path.read_text() == str(os.getpid())


def test_upload_limit_shifts_shorts_when_day_is_full(mock_settings, fake_render):
    mock_settings.config["upload"]["privacy"] = "public"
    mock_settings.rules["allow_public_upload"] = True
    mock_settings.rules["uploads_per_day_max"] = {"long": 1, "shorts": 1}

    first = execute(mock_settings, topic="amazon-fc-associate", clients=_clients(), today=TODAY)
    second = execute(mock_settings, topic="walmart-fc-associate", clients=_clients(), today=TODAY)
    a = load_episode(first.episode_dir).uploads
    b = load_episode(second.episode_dir).uploads
    assert b["long"]["slot_date"] != a["long"]["slot_date"]  # 하루 롱폼 1개
    used = [a[k]["slot_date"] for k in ("short_1", "short_2")]
    assert b["short_1"]["slot_date"] not in used and b["short_2"]["slot_date"] not in used
