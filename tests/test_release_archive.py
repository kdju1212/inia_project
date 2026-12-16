"""영상 보관(GitHub Releases) 준비와 지난 영상 목록 (실제 업로드 없음)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.build_site import archive_section, build
from scripts.release_episode import load_archive, main, prepare, release_tag


def _episode(root: Path, name: str = "20261216_amazon-fc-associate", with_long: bool = True) -> Path:
    ep = root / "episodes" / name
    (ep / "renders").mkdir(parents=True)
    (ep / "thumbs").mkdir()
    if with_long:
        (ep / "renders" / "long.mp4").write_bytes(b"long")
    (ep / "renders" / "short_1.mp4").write_bytes(b"short")
    (ep / "thumbs" / "thumbnail.jpg").write_bytes(b"jpg")
    (ep / "episode.json").write_text(json.dumps({
        "title": "Your First Day at Amazon", "job_title": "Warehouse Associate", "company": "Amazon",
        "chapters": [{"sentences": [{"end": 30.0}, {"end": 75.4}]}],
    }), encoding="utf-8")
    return ep


def test_prepare_collects_files_and_writes_release_info(tmp_path: Path):
    ep = _episode(tmp_path)
    out = tmp_path / "_release"
    assert prepare(ep, out, run_number=23, quick=True) is True
    assert sorted(p.name for p in (out / "files").iterdir()) == ["long.mp4", "short_1.mp4", "thumbnail.jpg"]
    assert (out / "tag.txt").read_text() == "ep-20261216_amazon-fc-associate-r23" == release_tag(ep.name, 23)
    assert (out / "title.txt").read_text() == "[테스트] 2026-12-16 Your First Day at Amazon"
    notes = (out / "notes.md").read_text()
    assert "1분 15초" in notes and "Warehouse Associate (Amazon)" in notes and "숏폼 1개" in notes


def test_prepare_skips_when_no_long_video(tmp_path: Path):
    assert prepare(_episode(tmp_path, with_long=False), tmp_path / "_release", 1) is False


def test_cli_fails_without_video(tmp_path: Path):
    with pytest.raises(SystemExit):
        main(["prepare", str(tmp_path / "_r"), "--run-number", "1", "--episodes", str(tmp_path / "none")])


def _release(tag: str, published: str, assets: list[str]) -> str:
    return json.dumps({
        "tag_name": tag, "name": f"title {tag}", "published_at": published,
        "html_url": f"https://github.com/o/r/releases/tag/{tag}",
        "assets": [{"name": n, "browser_download_url": f"https://dl/{tag}/{n}"} for n in assets],
    })


def test_load_archive_keeps_only_episode_releases_newest_first(tmp_path: Path):
    path = tmp_path / "archive.jsonl"
    path.write_text("\n".join([
        _release("ep-a-r1", "2026-12-10T00:00:00Z", ["long.mp4", "thumbnail.jpg", "short_2.mp4", "short_1.mp4"]),
        _release("v1.0", "2026-12-11T00:00:00Z", []),
        _release("ep-b-r2", "2026-12-12T00:00:00Z", ["long.mp4"]),
    ]) + "\n", encoding="utf-8")
    entries = load_archive(path)
    assert [e.tag for e in entries] == ["ep-b-r2", "ep-a-r1"]
    assert entries[1].short_urls == ["https://dl/ep-a-r1/short_1.mp4", "https://dl/ep-a-r1/short_2.mp4"]
    assert entries[0].thumb_url is None
    assert load_archive(tmp_path / "missing.jsonl") == []


def test_archive_section_hides_current_run_and_escapes(tmp_path: Path):
    path = tmp_path / "archive.jsonl"
    path.write_text("\n".join([
        _release("ep-a-r1", "2026-12-10T00:00:00Z", ["long.mp4", "thumbnail.jpg"]),
        _release("ep-b-r2", "2026-12-12T00:00:00Z", ["long.mp4"]),
    ]), encoding="utf-8")
    entries = load_archive(path)
    entries[1].title = "<b>x</b>"
    html = archive_section(entries, current_tag="ep-b-r2")
    assert "지난 영상 (1개)" in html and "ep-b-r2" not in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "preload=none" in html and "2026-12-10" in html
    assert archive_section(entries[:1], current_tag="ep-b-r2") == ""


def test_build_site_appends_archive(tmp_path: Path):
    _episode(tmp_path)
    index = build(tmp_path / "_site", tmp_path / "episodes", archive_html="<h2>지난 영상 (2개)</h2>")
    assert "지난 영상 (2개)" in index.read_text(encoding="utf-8")
    empty = build(tmp_path / "_site2", tmp_path / "none", archive_html="<h2>지난 영상 (2개)</h2>")
    assert "지난 영상 (2개)" in empty.read_text(encoding="utf-8")
