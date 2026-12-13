import json
from pathlib import Path

from scripts.build_site import build


def test_build_site_copies_videos_and_writes_index(tmp_path: Path):
    ep = tmp_path / "episodes" / "20261213_x"
    (ep / "renders").mkdir(parents=True)
    (ep / "thumbs").mkdir()
    (ep / "renders" / "long.mp4").write_bytes(b"v")
    (ep / "renders" / "short_1.mp4").write_bytes(b"s")
    (ep / "thumbs" / "thumbnail.jpg").write_bytes(b"t")
    (ep / "episode.json").write_text(json.dumps({
        "title": "First <Day>", "job_title": "x", "description": "desc",
        "facts": [{"category": "prep", "confidence": "high", "claim": "Bring ID"}],
    }), encoding="utf-8")
    out = tmp_path / "_site"
    index = build(out, tmp_path / "episodes")
    text = index.read_text(encoding="utf-8")
    assert "First &lt;Day&gt;" in text and 'src="renders/long.mp4"' in text and "short_1.mp4" in text
    assert (out / "renders" / "long.mp4").exists() and (out / "thumbs" / "thumbnail.jpg").exists()


def test_build_site_without_episodes(tmp_path: Path):
    index = build(tmp_path / "_site", tmp_path / "missing")
    assert "영상이 없습니다" in index.read_text(encoding="utf-8")
