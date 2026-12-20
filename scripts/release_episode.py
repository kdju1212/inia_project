"""완성된 영상을 GitHub Releases에 보관하기 위한 준비와, 보관 목록 읽기.

워크플로가 쓴다.
- prepare: 최신 에피소드의 롱폼, 숏폼, 썸네일을 한 폴더에 모으고 릴리스 태그, 제목, 설명을 파일로 쓴다.
  실제 업로드는 워크플로가 `gh release create`로 한다.
- 웹 페이지(build_site.py)는 load_archive()로 지난 영상 목록을 읽는다.

사용법: python scripts/release_episode.py prepare <출력 폴더> --run-number N [--quick]
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("release_episode")

REPO_ROOT = Path(__file__).resolve().parent.parent
TAG_PREFIX = "ep-"
# 직접 편집용으로 따로 받는 파일 (renders/extras/): 파일 이름 앞부분 -> 웹 페이지에 보일 이름
EXTRA_KINDS = {("voice_", ".mp3"): "음성만 (mp3)", ("clean_", ".mp4"): "자막·음성 없는 영상",
               ("subtitles_", ".srt"): "자막 파일 (srt)"}


def extra_label(name: str) -> str | None:
    return next((label for (prefix, suffix), label in EXTRA_KINDS.items()
                 if name.startswith(prefix) and name.endswith(suffix)), None)


def release_tag(episode_id: str, run_number: int) -> str:
    """같은 날 같은 주제를 다시 만들어도 겹치지 않게 실행 번호를 붙인다."""
    return f"{TAG_PREFIX}{episode_id}-r{run_number}"


def _duration_text(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}분 {secs}초" if minutes else f"{secs}초"


def prepare(episode_dir: Path, out_dir: Path, run_number: int, quick: bool = False) -> bool:
    """올릴 파일과 릴리스 정보를 out_dir에 만든다. 영상이 하나도 없으면 False (올릴 것이 없음).
    숏츠 전용 에피소드(한국어 숏츠 등)는 롱폼 없이 숏츠만 올린다."""
    long_mp4 = episode_dir / "renders" / "long.mp4"
    data = json.loads((episode_dir / "episode.json").read_text(encoding="utf-8"))
    short_only = data.get("video_format") == "short"
    has_shorts = any((episode_dir / "renders").glob("short_*.mp4"))
    if not (long_mp4.exists() or (short_only and has_shorts)):
        logger.warning("보관할 영상이 없음: %s", episode_dir)
        return False
    files = out_dir / "files"
    files.mkdir(parents=True, exist_ok=True)
    sources = [long_mp4, *sorted((episode_dir / "renders").glob("short_*.mp4")),
               episode_dir / "thumbs" / "thumbnail.jpg",
               *sorted(p for p in (episode_dir / "renders" / "extras").glob("*") if extra_label(p.name))]
    for src in sources:
        if src.exists():
            shutil.copy2(src, files / src.name)

    sentences = [s for c in data.get("chapters") or [] for s in c.get("sentences") or []]
    duration = max((s.get("end") or 0.0 for s in sentences), default=0.0)
    title = data.get("title") or data.get("job_title") or episode_dir.name
    date = episode_dir.name[:8]
    date_text = f"{date[:4]}-{date[4:6]}-{date[6:]}" if date.isdigit() else ""
    prefix = ("[테스트] " if quick else "") + ("[숏츠] " if short_only else "")
    shorts = len(list(files.glob("short_*.mp4")))
    if short_only:
        what = f"- 주제: {data.get('job_title', '')} ({data.get('language', '')} 숏츠)"
        length = f"- 숏츠 길이: {_duration_text(duration)}"
    else:
        what = f"- 직무: {data.get('job_title', '')}" + (f" ({data['company']})" if data.get("company") else "")
        length = f"- 롱폼 길이: {_duration_text(duration)}, 숏폼 {shorts}개"

    (out_dir / "tag.txt").write_text(release_tag(episode_dir.name, run_number), encoding="utf-8")
    (out_dir / "title.txt").write_text(f"{prefix}{date_text} {title}".strip(), encoding="utf-8")
    (out_dir / "notes.md").write_text(
        "\n".join([
            what,
            length,
            f"- 에피소드: `{episode_dir.name}`, 실행 번호 {run_number}" + (" (짧은 테스트)" if quick else ""),
            "",
            *(["- 직접 편집용: 음성만(voice_*.mp3), 자막·음성 없는 영상(clean_*.mp4), 자막(subtitles_*.srt)", ""]
              if any(extra_label(f.name) for f in files.iterdir()) else []),
            "필요 없으면 이 릴리스를 지워도 됩니다 (영상만 지워지고 코드는 그대로).",
        ]) + "\n",
        encoding="utf-8",
    )
    logger.info("보관 준비: %s (파일 %d개)", out_dir, len(list(files.iterdir())))
    return True


@dataclass
class ArchiveEntry:
    tag: str
    title: str
    published_at: str
    page_url: str
    long_url: str | None
    thumb_url: str | None
    short_urls: list[str]
    extras: list[tuple[str, str]] = field(default_factory=list)  # (보일 이름, 주소)


def load_archive(path: Path) -> list[ArchiveEntry]:
    """`gh api .../releases --jq '.[]'`가 한 줄에 하나씩 쓴 릴리스 JSON을 읽는다. 최신 순으로 돌려준다."""
    if not path.exists():
        return []
    entries: list[ArchiveEntry] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        release = json.loads(line)
        tag = str(release.get("tag_name") or "")
        if not tag.startswith(TAG_PREFIX):
            continue
        assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets") or []}
        entries.append(ArchiveEntry(
            tag=tag,
            title=str(release.get("name") or tag),
            published_at=str(release.get("published_at") or release.get("created_at") or ""),
            page_url=str(release.get("html_url") or ""),
            long_url=assets.get("long.mp4"),
            thumb_url=assets.get("thumbnail.jpg"),
            short_urls=[url for name, url in sorted(assets.items())
                        if name and name.startswith("short_") and name.endswith(".mp4")],
            extras=[(label, url) for name, url in sorted(assets.items())
                    if name and (label := extra_label(name))],
        ))
    return sorted(entries, key=lambda e: e.published_at, reverse=True)


def main(argv: list[str] | None = None) -> None:
    from scripts.build_site import latest_episode

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    prep = sub.add_parser("prepare", help="최신 에피소드를 릴리스로 올릴 준비")
    prep.add_argument("out_dir", type=Path)
    prep.add_argument("--run-number", type=int, required=True)
    prep.add_argument("--quick", action="store_true")
    prep.add_argument("--episodes", type=Path, default=REPO_ROOT / "episodes")
    args = parser.parse_args(argv)
    episode_dir = latest_episode(args.episodes)
    if episode_dir is None or not prepare(episode_dir, args.out_dir, args.run_number, args.quick):
        raise SystemExit("보관할 영상이 없습니다.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    main()
