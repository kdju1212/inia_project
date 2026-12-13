"""Phase 9: 성과 수집, 허용 키 검증, 주간 개선, 롤백."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from pipeline.analytics.collect import collect
from pipeline.clients.mock.analytics import MockAnalyticsClient
from pipeline.clients.mock.telegram import MockTelegramClient
from pipeline.core.db import init_db, save_config_snapshot
from pipeline.core.episode_io import create_episode_dir, save_episode
from pipeline.core.settings import Settings
from pipeline.improve import rollback, weekly
from pipeline.improve.allowed_keys import check_change, validate_changes
from pipeline.improve.config_io import apply_changes, load_config_doc
from pipeline.improve.metrics import classify_title
from pipeline.schemas.episode import Chapter, Episode, Sentence, ShortClip, StageState

TODAY = date(2026, 12, 13)
RULES = {"improve": {"max_changes_per_week": 3, "max_relative_change": 0.3, "rollback_if_drop": 0.25}}
CONFIG = {
    "models": {"llm": "a"},
    "budget": {"daily_usd": 12},
    "upload": {"privacy": "private"},
    "script": {"target_minutes": 12, "hook_seconds": 15},
    "shorts": {"count": 2, "type_weights": {"mistake": 1.0, "tip": 1.0}},
    "title": {"patterns_weight": {"question": 1.0}},
    "topics": {"category_weights": {"warehouse": 1.0}},
    "thumbnail": {"text_style": "bold_yellow_black_outline"},
}


def _decide(key, new, config=CONFIG, already=0):
    return validate_changes([{"key": key, "new": new}], config, RULES, already)[0]


# ---------------------------------------------------------------------------
# allowed_keys
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key,new", [
    ("models.llm", "b"),
    ("budget.daily_usd", 13),
    ("upload.privacy", "public"),
    ("version", 9),
    ("images.min_seconds_per_image", 6.5),  # config에 있어도 허용 목록에 없음
    ("shorts.type_weights", {"mistake": 1.2}),  # 묶음 통째 변경 금지
])
def test_disallowed_keys_are_rejected(key, new):
    decision = _decide(key, new)
    assert not decision.accepted


def test_new_weight_key_not_in_config_is_rejected():
    decision = _decide("shorts.type_weights.packing_list", 1.0)
    assert not decision.accepted and "config.yaml에 없는" in decision.verdict


@pytest.mark.parametrize("key,new,reason", [
    ("script.target_minutes", 20, "범위"),
    ("script.target_minutes", 7, "범위"),
    ("script.hook_seconds", 30, "변화폭"),  # 범위 안이지만 15→30은 100%
    ("shorts.type_weights.mistake", 1.5, "변화폭"),
    ("thumbnail.text_style", "comic_sans", "허용 값"),
    ("script.hook_seconds", "12", "숫자"),
    ("shorts.count", 2.5, "정수"),
    ("script.target_minutes", 12, "변화 없음"),
])
def test_range_and_relative_change_limits(key, new, reason):
    decision = _decide(key, new)
    assert not decision.accepted
    assert reason in decision.verdict


def test_valid_changes_are_accepted():
    assert _decide("script.hook_seconds", 12).accepted
    assert _decide("shorts.type_weights.mistake", 1.3).accepted
    assert _decide("thumbnail.text_style", "bold_white_black_outline").accepted
    # 작은 정수는 30%를 넘어도 한 칸(±1) 이동은 허용
    decision = _decide("shorts.count", 3)
    assert decision.accepted and decision.new == 3


def test_weekly_change_limit():
    proposals = [
        {"key": "script.hook_seconds", "new": 12},
        {"key": "shorts.type_weights.mistake", "new": 1.2},
        {"key": "shorts.type_weights.tip", "new": 0.8},
    ]
    decisions = validate_changes(proposals, CONFIG, RULES, already_changed_this_week=1)
    assert [d.accepted for d in decisions] == [True, True, False]
    assert "주당 변경 수" in decisions[2].verdict
    # 같은 키 두 번은 거부
    decisions = validate_changes(proposals[:1] * 2, CONFIG, RULES)
    assert [d.accepted for d in decisions] == [True, False]


def test_check_change_zero_current():
    assert "0" in check_change("shorts.type_weights.tip", 0, 0.1, 0.3)


def test_config_io_preserves_comments_and_bumps_version(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "version: 4\n"
        "# 대본 설정\n"
        "script:\n"
        "  target_minutes: 12   # 영상 목표 길이\n"
        "  hook_seconds: 15\n"
        "shorts:\n"
        "  type_weights: {mistake: 1.0, tip: 1.0}\n",
        encoding="utf-8",
    )
    version, config_version = apply_changes(path, {"script.hook_seconds": 12, "shorts.type_weights.mistake": 1.2})
    text = path.read_text(encoding="utf-8")
    assert version == 5 and len(config_version) == 8
    assert "# 대본 설정" in text and "# 영상 목표 길이" in text
    assert "hook_seconds: 12" in text and "mistake: 1.2" in text
    assert text.index("script:") < text.index("shorts:")


def test_classify_title():
    assert classify_title("What Happens on Your First Day at Amazon?") == "question"
    assert classify_title("How to Survive Day One at Target") == "how_to"
    assert classify_title("7 Mistakes New Nurses Make") == "mistakes"
    assert classify_title("Your First Day as a Barista") == "first_day"


# ---------------------------------------------------------------------------
# 에피소드/지표 만들기 도우미
# ---------------------------------------------------------------------------


def _make_episode(settings: Settings, episode_id: str, created: date, long_id: str,
                  slot: date, short_ids: tuple[str, ...] = (), title: str = "Your First Day") -> Episode:
    sentence = Sentence(id="s1", text="Hi.", fact_ids=[], image_prompt="x", emphasis=None,
                        short_candidate=None, start=0.0, end=600.0)
    episode = Episode(
        id=episode_id,
        topic_slug="amazon-fc-associate",
        job_title="Amazon Warehouse Associate",
        company="Amazon",
        created_at=datetime(created.year, created.month, created.day, 8, tzinfo=timezone.utc),
        config_version=settings.config_version,
        chapters=[Chapter(id="c1", title="Intro", sentences=[sentence])],
        shorts=[ShortClip(id=f"short_{i + 1}", type="mistake", hook="h", sentence_ids=["s1"], caption="c")
                for i in range(len(short_ids))],
        title=title,
        stages={"s09_upload": StageState(status="done")},
    )
    episode.uploads["long"] = {"video_id": long_id, "slot_date": slot.isoformat()}
    for i, short_id in enumerate(short_ids):
        episode.uploads[f"short_{i + 1}"] = {"video_id": short_id, "slot_date": (slot + timedelta(days=i + 1)).isoformat()}
    save_episode(episode, create_episode_dir(settings.repo_root, episode_id))
    return episode


def _insert_metric(conn, video_id: str, episode_id: str, views: int, published: date, collected: date) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO metrics_daily (ts, video_id, episode_id, config_version, date, views, "
        "average_view_percentage, judgeable, kind, publish_date) VALUES (?, ?, ?, 'v', ?, ?, 40, 1, 'long', ?)",
        (collected.isoformat(), video_id, episode_id, collected.isoformat(), views, published.isoformat()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------


def test_collect_saves_metrics_and_judgeable_flag(mock_settings):
    _make_episode(mock_settings, "20261201_old", date(2026, 12, 1), "old_long", date(2026, 12, 1), ("old_s1",))
    _make_episode(mock_settings, "20261212_new", date(2026, 12, 12), "new_long", date(2026, 12, 12))
    _make_episode(mock_settings, "20261213_future", date(2026, 12, 13), "future_long", date(2026, 12, 15))

    result = collect(mock_settings, analytics=MockAnalyticsClient(), today=TODAY)
    assert (result.collected, result.judgeable, result.skipped_unpublished) == (3, 2, 1)

    conn = init_db(mock_settings.db_path)
    rows = {r[0]: r[1:] for r in conn.execute("SELECT video_id, judgeable, kind, views FROM metrics_daily")}
    assert rows["old_long"][:2] == (1, "long")
    assert rows["old_s1"][:2] == (1, "short")
    assert rows["new_long"][0] == 0  # 3일 미만: 수집은 하되 판단 제외
    assert "future_long" not in rows
    assert conn.execute("SELECT COUNT(*) FROM metrics_retention WHERE video_id='old_long'").fetchone()[0] > 0
    terms = conn.execute(
        "SELECT COUNT(*) FROM metrics_traffic WHERE video_id='old_long' AND traffic_source_detail IS NOT NULL"
    ).fetchone()[0]
    assert terms > 0

    # 같은 날 다시 돌려도 중복 행이 생기지 않는다
    collect(mock_settings, analytics=MockAnalyticsClient(), today=TODAY)
    assert conn.execute("SELECT COUNT(*) FROM metrics_daily").fetchone()[0] == 3
    retention_rows = conn.execute("SELECT COUNT(*) FROM metrics_retention WHERE video_id='old_long'").fetchone()[0]
    assert retention_rows == len(MockAnalyticsClient().retention("old_long"))


# ---------------------------------------------------------------------------
# weekly
# ---------------------------------------------------------------------------


def _seed_judgeable_episodes(settings: Settings, count: int = 4) -> None:
    conn = init_db(settings.db_path)
    save_config_snapshot(conn, settings.config_version, settings.config)
    for i in range(count):
        created = TODAY - timedelta(days=10 + i)
        episode = _make_episode(settings, f"2026120{i}_ep{i}", created, f"long_{i}", created)
        _insert_metric(conn, f"long_{i}", episode.id, 100 * (i + 1), created, TODAY)
    conn.close()


def test_weekly_dry_run_does_not_touch_config(mock_settings):
    _seed_judgeable_episodes(mock_settings)
    config_path = mock_settings.repo_root / "config.yaml"
    before = config_path.read_bytes()
    telegram = MockTelegramClient()

    result = weekly.run(mock_settings, today=TODAY, dry_run=True, clients={"telegram": telegram})

    assert config_path.read_bytes() == before
    conn = init_db(mock_settings.db_path)
    assert conn.execute("SELECT COUNT(*) FROM config_history").fetchone()[0] == 0
    accepted = {d.key for d in result.decisions if d.accepted}
    rejected = {d.key: d.verdict for d in result.decisions if not d.accepted}
    assert accepted == {"shorts.type_weights.mistake", "script.hook_seconds"}
    assert set(rejected) == {"models.llm", "script.target_minutes"}
    assert "dry-run" in result.message and "models.llm" in result.message
    assert result.summary["judgeable_episodes"] == 4
    assert result.summary["by_category"]["warehouse"]["n"] == 4


def test_weekly_applies_changes_and_records_history(mock_settings):
    _seed_judgeable_episodes(mock_settings)
    config_path = mock_settings.repo_root / "config.yaml"
    old_text = config_path.read_text(encoding="utf-8")
    telegram = MockTelegramClient()

    result = weekly.run(mock_settings, today=TODAY, clients={"telegram": telegram})

    doc = load_config_doc(config_path)
    assert doc["script"]["hook_seconds"] == 12
    assert doc["shorts"]["type_weights"]["mistake"] == 1.2
    assert doc["models"]["llm"] == "claude-sonnet-5-5"
    assert doc["version"] == result.applied_version == 2
    new_text = config_path.read_text(encoding="utf-8")
    # 주석이 그대로 남아 있다
    old_comments = [line.split("#", 1)[1] for line in old_text.splitlines() if "#" in line]
    assert all(comment in new_text for comment in old_comments)

    conn = init_db(mock_settings.db_path)
    rows = conn.execute("SELECT key, old_value, new_value, kind FROM config_history ORDER BY key").fetchall()
    assert rows == [("script.hook_seconds", "15", "12", "change"), ("shorts.type_weights.mistake", "1.0", "1.2", "change")]
    assert telegram.sent and "주간 개선" in telegram.sent[-1]

    # 같은 주에 다시 돌리면 이미 2건 바꿨으므로 한도(3)까지 1건만 더 통과할 수 있다
    assert weekly.changes_this_week(conn, TODAY) == 2
    more = validate_changes(
        [{"key": "shorts.type_weights.tip", "new": 1.1}, {"key": "script.target_minutes", "new": 13}],
        load_config_doc(config_path), mock_settings.rules, weekly.changes_this_week(conn, TODAY),
    )
    assert [d.accepted for d in more] == [True, False]


# ---------------------------------------------------------------------------
# rollback
# ---------------------------------------------------------------------------


def _seed_change(settings: Settings, changed: date, before_views: int, after_views: int) -> None:
    """changed 전후 14일에 에피소드 3개씩, 그리고 hook_seconds 15→12 변경 이력."""
    conn = init_db(settings.db_path)
    for i in range(3):
        for label, created, views in (("b", changed - timedelta(days=3 + i), before_views),
                                      ("a", changed + timedelta(days=1 + i), after_views)):
            episode_id = f"{created:%Y%m%d}_{label}{i}"
            _make_episode(settings, episode_id, created, f"{label}{i}", created)
            _insert_metric(conn, f"{label}{i}", episode_id, views * 10, created, created + timedelta(days=10))
    conn.execute(
        "INSERT INTO config_history (ts, version, key, old_value, new_value, reason) VALUES (?, 2, ?, ?, ?, ?)",
        (datetime(changed.year, changed.month, changed.day, tzinfo=timezone.utc).isoformat(),
         "script.hook_seconds", "15", "12", "test"),
    )
    conn.commit()
    conn.close()
    apply_changes(settings.repo_root / "config.yaml", {"script.hook_seconds": 12})


def test_rollback_when_performance_drops(mock_settings):
    changed = TODAY - timedelta(days=20)
    _seed_change(mock_settings, changed, before_views=100, after_views=50)  # 50% 하락

    decisions = rollback.run(mock_settings, today=TODAY)

    assert [d.action for d in decisions] == ["rollback"]
    assert load_config_doc(mock_settings.repo_root / "config.yaml")["script"]["hook_seconds"] == 15
    conn = init_db(mock_settings.db_path)
    original = conn.execute("SELECT rolled_back, evaluated_at FROM config_history WHERE kind='change'").fetchone()
    assert original[0] == 1 and original[1]
    assert conn.execute("SELECT COUNT(*) FROM config_history WHERE kind='rollback'").fetchone()[0] == 1
    # 한 번 평가한 변경은 다시 평가하지 않는다
    assert rollback.run(mock_settings, today=TODAY) == []


def test_no_rollback_when_drop_is_small(mock_settings):
    changed = TODAY - timedelta(days=20)
    _seed_change(mock_settings, changed, before_views=100, after_views=90)  # 10% 하락

    decisions = rollback.run(mock_settings, today=TODAY)

    assert [d.action for d in decisions] == ["keep"]
    assert load_config_doc(mock_settings.repo_root / "config.yaml")["script"]["hook_seconds"] == 12


def test_rollback_waits_for_two_weeks_and_samples(mock_settings):
    changed = TODAY - timedelta(days=10)
    _seed_change(mock_settings, changed, before_views=100, after_views=10)
    assert rollback.run(mock_settings, today=TODAY) == []  # 아직 14일이 안 지남

    conn = init_db(mock_settings.db_path)
    conn.execute("DELETE FROM metrics_daily WHERE video_id LIKE 'a%'")
    conn.commit()
    decisions = rollback.run(mock_settings, today=TODAY + timedelta(days=5))
    assert [d.action for d in decisions] == ["wait"]  # 변경 후 샘플 부족


def test_rollback_dry_run_changes_nothing(mock_settings):
    changed = TODAY - timedelta(days=20)
    _seed_change(mock_settings, changed, before_views=100, after_views=50)
    path: Path = mock_settings.repo_root / "config.yaml"
    before = path.read_bytes()
    decisions = rollback.run(mock_settings, today=TODAY, dry_run=True)
    assert [d.action for d in decisions] == ["rollback"]
    assert path.read_bytes() == before
    conn = init_db(mock_settings.db_path)
    assert conn.execute("SELECT evaluated_at FROM config_history").fetchone()[0] is None


def test_history_values_are_json(mock_settings):
    _seed_judgeable_episodes(mock_settings)
    weekly.run(mock_settings, today=TODAY, clients={"telegram": MockTelegramClient()})
    conn = init_db(mock_settings.db_path)
    for old, new in conn.execute("SELECT old_value, new_value FROM config_history"):
        json.loads(old)
        json.loads(new)
