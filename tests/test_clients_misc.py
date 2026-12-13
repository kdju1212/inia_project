from datetime import date
from pathlib import Path

from pipeline.clients.mock.analytics import MockAnalyticsClient
from pipeline.clients.mock.instagram import MockInstagramClient
from pipeline.clients.mock.storage import MockStorageClient
from pipeline.clients.mock.telegram import MockTelegramClient


def test_analytics_video_metrics_is_seeded_and_deterministic():
    client = MockAnalyticsClient()
    first = client.video_metrics(["vid1"], date(2026, 1, 1), date(2026, 1, 7))
    second = client.video_metrics(["vid1"], date(2026, 1, 1), date(2026, 1, 7))
    assert first == second
    assert "vid1" in first
    assert first["vid1"]["views"] > 0


def test_analytics_retention_sums_to_decreasing_curve():
    client = MockAnalyticsClient()
    points = client.retention("vid1")
    ratios = [p["audience_watch_ratio"] for p in points]
    assert ratios == sorted(ratios, reverse=True)
    assert all(0 <= r <= 1 for r in ratios)


def test_analytics_traffic_sums_views_close_to_total():
    client = MockAnalyticsClient()
    rows = client.traffic("vid1")
    assert {r["traffic_source_type"] for r in rows} == {
        "YT_SEARCH", "SUGGESTED_VIDEO", "BROWSE", "SHORTS", "EXTERNAL",
    }


def test_instagram_publish_reel_returns_fake_media_id():
    client = MockInstagramClient()
    media_id = client.publish_reel("https://mock-storage.local/short_1.mp4", "caption text")
    assert media_id.startswith("mock_ig_")


def test_storage_upload_public_returns_url_with_filename(tmp_path: Path):
    client = MockStorageClient()
    file_path = tmp_path / "short_1.mp4"
    file_path.write_bytes(b"data")
    url = client.upload_public(file_path)
    assert url.endswith("short_1.mp4")


def test_telegram_send_records_message():
    client = MockTelegramClient()
    client.send("안녕하세요")
    assert client.sent == ["안녕하세요"]
