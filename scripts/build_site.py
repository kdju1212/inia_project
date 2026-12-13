"""완성된 에피소드를 브라우저에서 볼 수 있는 정적 페이지(index.html)로 만든다.

GitHub Actions의 make-video 워크플로가 GitHub Pages에 올릴 때 쓴다.
사용법: python scripts/build_site.py <출력 폴더>
"""

from __future__ import annotations

import html
import json
import logging
import shutil
import sys
from pathlib import Path

logger = logging.getLogger("build_site")

REPO_ROOT = Path(__file__).resolve().parent.parent


def latest_episode(episodes_dir: Path) -> Path | None:
    candidates = [p for p in episodes_dir.iterdir() if (p / "episode.json").exists()] if episodes_dir.exists() else []
    return max(candidates, key=lambda p: (p / "episode.json").stat().st_mtime, default=None)


def build(out_dir: Path, episodes_dir: Path = REPO_ROOT / "episodes") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    episode_dir = latest_episode(episodes_dir)
    if episode_dir is None:
        (out_dir / "index.html").write_text(_page("영상 없음", "<p>아직 만들어진 영상이 없습니다.</p>"), encoding="utf-8")
        return out_dir / "index.html"

    data = json.loads((episode_dir / "episode.json").read_text(encoding="utf-8"))
    title = data.get("title") or data.get("job_title") or episode_dir.name
    parts: list[str] = [f"<p class=meta>{html.escape(episode_dir.name)}</p>"]

    def copy(rel: str) -> str | None:
        src = episode_dir / rel
        if not src.exists():
            return None
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return rel

    long_mp4 = copy("renders/long.mp4")
    thumb = copy("thumbs/thumbnail.jpg")
    if long_mp4:
        poster = f' poster="{thumb}"' if thumb else ""
        parts.append(f"<h2>롱폼</h2><video controls preload=metadata{poster} src=\"{long_mp4}\"></video>")
    shorts = [copy(p.relative_to(episode_dir).as_posix()) for p in sorted((episode_dir / "renders").glob("short_*.mp4"))]
    shorts = [s for s in shorts if s]
    if shorts:
        players = "".join(f"<video class=short controls preload=metadata src=\"{s}\"></video>" for s in shorts)
        parts.append(f"<h2>숏폼</h2><div class=shorts>{players}</div>")
    if thumb:
        parts.append(f"<h2>썸네일</h2><img src=\"{thumb}\" alt=\"thumbnail\">")
    if data.get("description"):
        parts.append(f"<h2>설명</h2><pre>{html.escape(data['description'])}</pre>")
    facts = data.get("facts") or []
    if facts:
        items = "".join(
            f"<li><b>{html.escape(f.get('category', ''))}</b> ({html.escape(f.get('confidence', ''))}) "
            f"{html.escape(f.get('claim', ''))}</li>"
            for f in facts
        )
        parts.append(f"<details><summary>리서치 사실 {len(facts)}개</summary><ul>{items}</ul></details>")

    index = out_dir / "index.html"
    index.write_text(_page(title, "\n".join(parts)), encoding="utf-8")
    logger.info("페이지 생성: %s (%s)", index, episode_dir.name)
    return index


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{html.escape(title)}</title>
<style>
:root {{ --bg:#fafafa; --fg:#1a1a1a; --muted:#666; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141414; --fg:#eee; --muted:#999; }} }}
body {{ margin:0 auto; max-width:960px; padding:16px; background:var(--bg); color:var(--fg);
  font-family:system-ui,-apple-system,"Segoe UI",sans-serif; line-height:1.5; }}
h1 {{ font-size:1.4rem; }} h2 {{ font-size:1.1rem; margin-top:2rem; }}
.meta {{ color:var(--muted); font-size:.9rem; }}
video, img {{ width:100%; border-radius:8px; background:#000; }}
.shorts {{ display:flex; gap:12px; flex-wrap:wrap; }}
video.short {{ width:min(100%, 320px); aspect-ratio:9/16; }}
pre {{ white-space:pre-wrap; }}
</style></head>
<body><h1>{html.escape(title)}</h1>
{body}
</body></html>
"""


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "_site"))
