import json
from pathlib import Path

from pipeline.clients.mock.youtube import MockYouTubeClient


def test_upload_video_returns_id_and_logs_to_episode_logs(tmp_path: Path):
    episode_dir = tmp_path / "20261213_amazon-fc-associate"
    (episode_dir / "renders").mkdir(parents=True)
    video_path = episode_dir / "renders" / "long.mp4"
    video_path.write_bytes(b"fake video bytes")

    client = MockYouTubeClient()
    video_id = client.upload_video(
        video_path, "Test Title", "Test description", ["tag1", "tag2"],
        privacy="private", publish_at=None,
    )

    assert video_id.startswith("mock_")

    log_path = episode_dir / "logs" / "upload_mock.json"
    records = json.loads(log_path.read_text(encoding="utf-8"))
    assert len(records) == 1
    assert records[0]["action"] == "upload_video"
    assert records[0]["video_id"] == video_id
    assert records[0]["title"] == "Test Title"


def test_set_thumbnail_appends_to_same_log(tmp_path: Path):
    episode_dir = tmp_path / "20261213_amazon-fc-associate"
    (episode_dir / "renders").mkdir(parents=True)
    (episode_dir / "thumbs").mkdir(parents=True)
    video_path = episode_dir / "renders" / "long.mp4"
    video_path.write_bytes(b"fake video bytes")
    thumb_path = episode_dir / "thumbs" / "final.jpg"
    thumb_path.write_bytes(b"fake jpg bytes")

    client = MockYouTubeClient()
    video_id = client.upload_video(video_path, "T", "D", [], privacy="private", publish_at=None)
    client.set_thumbnail(video_id, thumb_path)

    log_path = episode_dir / "logs" / "upload_mock.json"
    records = json.loads(log_path.read_text(encoding="utf-8"))
    assert len(records) == 2
    assert records[1]["action"] == "set_thumbnail"
    assert records[1]["video_id"] == video_id
