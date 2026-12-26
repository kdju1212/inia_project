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


def test_clip_test_page_lists_clip_test_releases(tmp_path: Path):
    import json

    from scripts.build_site import load_clip_tests

    archive = tmp_path / "archive.jsonl"
    rows = [
        {"tag_name": "clip-test-2", "name": "AI 영상 시험 2", "body": "비용 $0.85", "published_at": "2026-12-25T10:00:00Z",
         "html_url": "https://x/r2", "assets": [
             {"name": "ai_clip_test.mp4", "browser_download_url": "https://x/v2.mp4"},
             {"name": "scene1.png", "browser_download_url": "https://x/s1.png"}]},
        {"tag_name": "ep-20261225_ko-short-ab-r1", "name": "숏츠", "assets": []},
    ]
    archive.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    tests = load_clip_tests(archive)
    assert [t["tag"] for t in tests] == ["clip-test-2"]
    out = tmp_path / "_site"
    build(out, tmp_path / "missing", clip_tests=tests)
    page = (out / "ai.html").read_text(encoding="utf-8")
    assert "https://x/v2.mp4" in page and "https://x/s1.png" in page and "비용 $0.85" in page
    assert 'href="ai.html"' in (out / "index.html").read_text(encoding="utf-8")


def test_town_page_lists_town_releases(tmp_path: Path):
    import json

    from scripts.build_site import load_town_videos

    archive = tmp_path / "archive.jsonl"
    rows = [
        {"tag_name": "town-29", "name": "마을 이야기 29: 인사", "published_at": "2026-12-26T07:40:00Z",
         "html_url": "https://x/t29", "assets": [
             {"name": "out.mp4", "browser_download_url": "https://x/t29.mp4"},
             {"name": "captions.srt", "browser_download_url": "https://x/t29.srt"}]},
        {"tag_name": "town-28", "name": "마을 이야기 28", "published_at": "2026-12-26T07:10:00Z", "assets": []},
        {"tag_name": "clip-test-2", "name": "AI 영상 시험 2", "assets": []},
    ]
    archive.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    videos = load_town_videos(archive)
    assert [v["tag"] for v in videos] == ["town-29", "town-28"]
    out = tmp_path / "_site"
    build(out, tmp_path / "missing", town_videos=videos)
    page = (out / "town.html").read_text(encoding="utf-8")
    assert "https://x/t29.mp4" in page and "https://x/t29.srt" in page and "마을 이야기 28" in page
    assert 'href="town.html"' in (out / "index.html").read_text(encoding="utf-8")
