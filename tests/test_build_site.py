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


def _episode(tmp_path: Path) -> Path:
    ep = tmp_path / "episodes" / "20261213_y"
    (ep / "renders").mkdir(parents=True)
    (ep / "renders" / "long.mp4").write_bytes(b"v")
    (ep / "episode.json").write_text(json.dumps({
        "title": "First Day", "job_title": "x", "description": "About the day",
        "chapters": [{"id": "c01", "title": "Hook", "sentences": [{"text": "Welcome."}, {"text": "Let's go."}]}],
        "facts": [{"category": "prep", "confidence": "high", "claim": "Bring ID"}],
    }), encoding="utf-8")
    return ep


def test_build_site_shows_korean_translation(tmp_path: Path):
    from pipeline.clients.mock.llm import MockLLMClient

    from conftest import FIXTURES_DIR

    _episode(tmp_path)
    usages: list[object] = []
    text = build(tmp_path / "_site", tmp_path / "episodes", llm=MockLLMClient(FIXTURES_DIR),
                 on_usage=usages.append).read_text(encoding="utf-8")
    for expected in ("[번역] First Day", "[번역] About the day", "[번역] Hook", "[번역] Welcome.",
                     "[번역] Let&#x27;s go.", "[번역] Bring ID", "출근 전 준비", "신뢰도 높음", "원제: First Day"):
        assert expected in text, expected
    assert len(usages) == 1


def test_translation_failure_falls_back_to_english(tmp_path: Path):
    class _Broken:
        last_usage = None

        def complete_json(self, *args, **kwargs):
            raise RuntimeError("429")

    _episode(tmp_path)
    text = build(tmp_path / "_site", tmp_path / "episodes", llm=_Broken()).read_text(encoding="utf-8")
    assert "<h1>First Day</h1>" in text and "Welcome." in text
