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
from typing import Any, Callable

logger = logging.getLogger("build_site")

REPO_ROOT = Path(__file__).resolve().parent.parent
TRANSLATE_CHUNK = 30  # 한 번에 번역할 문장 수 (무료 LLM 토큰 한도 고려)


def translate_texts(llm: Any, texts: list[str], on_usage: Callable[[Any], None] | None = None) -> list[str]:
    """영어 문장들을 한국어로 번역한다. 실패한 묶음은 원문 그대로 돌려준다 (페이지는 항상 만든다)."""
    from pipeline.schemas.llm_outputs import TranslationOutput

    out: list[str] = []
    for start in range(0, len(texts), TRANSLATE_CHUNK):
        chunk = texts[start:start + TRANSLATE_CHUNK]
        try:
            raw = llm.complete_json(
                "translate_ko", {"texts_json": json.dumps(chunk, ensure_ascii=False)}, TranslationOutput
            )
            if on_usage:
                on_usage(getattr(llm, "last_usage", None))
            items = TranslationOutput.model_validate(raw).items
            if len(items) != len(chunk):
                raise ValueError(f"번역 개수 불일치 {len(items)} != {len(chunk)}")
            out.extend(items)
        except Exception as exc:  # noqa: BLE001
            logger.warning("번역 실패, 원문으로 표시: %s", str(exc)[:300])
            out.extend(chunk)
    return out


CATEGORY_KO = {
    "prep": "출근 전 준비", "arrival": "도착", "orientation": "오리엔테이션", "tasks": "업무",
    "breaks": "휴식", "pay": "급여", "end_of_shift": "퇴근", "mistakes": "흔한 실수", "other": "기타",
}
CONFIDENCE_KO = {"high": "높음", "medium": "보통", "low": "낮음"}


def latest_episode(episodes_dir: Path) -> Path | None:
    candidates = [p for p in episodes_dir.iterdir() if (p / "episode.json").exists()] if episodes_dir.exists() else []
    return max(candidates, key=lambda p: (p / "episode.json").stat().st_mtime, default=None)


def build(out_dir: Path, episodes_dir: Path = REPO_ROOT / "episodes", llm: Any = None,
          on_usage: Callable[[Any], None] | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    episode_dir = latest_episode(episodes_dir)
    if episode_dir is None:
        (out_dir / "index.html").write_text(_page("영상 없음", "<p>아직 만들어진 영상이 없습니다.</p>"), encoding="utf-8")
        return out_dir / "index.html"

    data = json.loads((episode_dir / "episode.json").read_text(encoding="utf-8"))
    title_en = data.get("title") or data.get("job_title") or episode_dir.name
    description_en = data.get("description") or ""
    facts = data.get("facts") or []
    chapters = data.get("chapters") or []
    sentences_en = [s.get("text", "") for c in chapters for s in c.get("sentences") or []]
    chapter_titles_en = [c.get("title", "") for c in chapters]

    # 페이지는 한국어로 보여 준다: [제목, 설명, 챕터 제목들, 대본 문장들, 사실들]을 한 번에 번역
    originals = [title_en, description_en, *chapter_titles_en, *sentences_en, *[f.get("claim", "") for f in facts]]
    translated = translate_texts(llm, originals, on_usage) if llm is not None else originals
    it = iter(translated)
    title, description = next(it), next(it)
    chapter_titles = [next(it) for _ in chapter_titles_en]
    sentences = [next(it) for _ in sentences_en]
    claims = [next(it) for _ in facts]

    parts: list[str] = [f"<p class=meta>원제: {html.escape(title_en)}<br>{html.escape(episode_dir.name)}</p>"]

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
    if description:
        parts.append(f"<h2>영상 설명</h2><pre>{html.escape(description)}</pre>")
    if chapters:
        blocks: list[str] = []
        pos = 0
        for chapter, chapter_title in zip(chapters, chapter_titles):
            count = len(chapter.get("sentences") or [])
            lines = "".join(f"<p>{html.escape(t)}</p>" for t in sentences[pos:pos + count])
            pos += count
            blocks.append(f"<h3>{html.escape(chapter_title)}</h3>{lines}")
        parts.append(f"<h2>대본 (한국어 번역)</h2><div class=script>{''.join(blocks)}</div>")
    if facts:
        items = "".join(
            f"<li><b>{html.escape(CATEGORY_KO.get(f.get('category', ''), f.get('category', '')))}</b> "
            f"(신뢰도 {html.escape(CONFIDENCE_KO.get(f.get('confidence', ''), f.get('confidence', '')))}) "
            f"{html.escape(claim)}</li>"
            for f, claim in zip(facts, claims)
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
pre {{ white-space:pre-wrap; font-family:inherit; }}
h3 {{ font-size:1rem; margin:1.2rem 0 .3rem; }}
.script p {{ margin:.3rem 0; }}
</style></head>
<body><h1>{html.escape(title)}</h1>
{body}
</body></html>
"""


def main(out_dir: Path) -> None:
    from pipeline.clients import get_client
    from pipeline.core.costs import CostRecorder
    from pipeline.core.db import init_db
    from pipeline.core.settings import load_settings

    settings = load_settings()
    llm = get_client("llm", settings)
    episode_dir = latest_episode(REPO_ROOT / "episodes")
    conn = init_db(settings.db_path)
    recorder = CostRecorder(conn, settings.pricing_path, episode_dir.name if episode_dir else "web", "web",
                            enabled=not settings.is_mock("llm"))
    try:
        build(out_dir, llm=llm, on_usage=recorder.record_llm)
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "_site"))
