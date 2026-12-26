"""완성된 에피소드를 브라우저에서 볼 수 있는 정적 페이지(index.html)로 만든다.

GitHub Actions의 make-video 워크플로가 GitHub Pages에 올릴 때 쓴다.
사용법: python scripts/build_site.py <출력 폴더> [--usage-history usage/costs.jsonl]
                                    [--archive releases.jsonl --current-tag ep-...]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("build_site")

REPO_ROOT = Path(__file__).resolve().parent.parent
from scripts.release_episode import extra_label  # noqa: E402

TRANSLATE_CHUNK = 30  # 한 번에 번역할 문장 수 (무료 LLM 토큰 한도 고려)
# 이 머리말로 시작하는 이슈(저장소 주인이 연 것)가 한국어 숏츠 만들기를 시작한다 (.github/workflows/make-video.yml)
KO_SHORT_ISSUE_PREFIX = "[숏츠]"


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


UNIT_KO = {
    "chars": "자", "tokens": "토큰", "searches": "회", "credits": "크레딧", "images": "장",
    "input_tokens": "입력 토큰", "output_tokens": "출력 토큰", "cache_write_tokens": "캐시 쓰기 토큰",
    "cache_read_tokens": "캐시 읽기 토큰", "gb_months": "GB·월",
}
PERIOD_KO = {"month": "이번 달", "day": "오늘 (UTC)", "total": "전체"}
SERVICE_KO = {
    "google_tts": "구글 음성", "elevenlabs": "ElevenLabs 음성", "groq": "Groq 대본 AI", "anthropic": "Claude",
    "openai_compat": "대본 AI", "tavily": "Tavily 검색", "replicate": "Replicate 이미지",
    "cloudflare": "Cloudflare 이미지", "gemini": "Gemini 이미지", "storage": "저장소",
}


def _amount_text(value: float, unit: str) -> str:
    if unit == "usd":
        return f"${value:,.3f}"
    number = f"{value:,.0f}" if float(value).is_integer() or value >= 100 else f"{value:,.2f}"
    return f"{number} {UNIT_KO.get(unit, unit)}"


def usage_section(lines: list[Any], episode_rows: list[dict]) -> str:
    """남은 무료 사용량 표 + 이번 영상 사용량 표 (HTML)."""
    parts: list[str] = ["<h2>사용량</h2>"]
    if lines:
        cards = []
        for line in lines:
            remaining = line.remaining
            meter = ""
            if line.limit:
                meter = f"<meter min=0 max=1 low=0.7 high=0.9 optimum=0 value={min(line.used / line.limit, 1):.3f}></meter>"
            head = (f"<b>{_amount_text(remaining, line.unit)}</b> 남음 / {_amount_text(line.limit, line.unit)}"
                    if remaining is not None and line.limit is not None else "")
            reset = f" · {html.escape(line.resets_at)} 초기화" if line.resets_at else ""
            cards.append(
                f"<div class=quota><div class=qtitle>{html.escape(line.label)}</div>"
                f"<div class=qnum>{head}</div>{meter}"
                f"<small>{PERIOD_KO.get(line.period, line.period)} {_amount_text(line.used, line.unit)} 사용"
                f" · {html.escape(line.source)}{reset}</small></div>"
            )
        parts.append(
            "<h3>남은 무료 사용량</h3><div class=quotas>" + "".join(cards) + "</div>"
            "<p class=meta>조회: 서비스가 직접 알려 준 값. 추정: 이 파이프라인이 쓴 양을 더한 값이라, "
            "같은 키를 다른 곳에서 쓰면 실제로 남은 양은 더 적습니다.</p>"
        )
    if episode_rows:
        rows = "".join(
            f"<tr><td>{html.escape(SERVICE_KO.get(str(r['provider']), str(r['provider'])))}</td>"
            f"<td>{html.escape(str(r['model'] or '-'))}</td>"
            f"<td>{_amount_text(r['quantity'], str(r['unit']))}</td><td>${r['usd']:,.3f}</td></tr>"
            for r in episode_rows
        )
        total = sum(r["usd"] for r in episode_rows)
        parts.append(
            "<h3>이번 영상 사용량</h3><div class=table><table><tr><th>서비스</th><th>모델</th><th>사용</th><th>비용</th></tr>"
            f"{rows}<tr><td colspan=3><b>합계</b></td><td><b>${total:,.3f}</b></td></tr></table></div>"
        )
    return "\n".join(parts) if len(parts) > 1 else ""


def archive_section(entries: list[Any], current_tag: str | None = None) -> str:
    """GitHub Releases에 보관된 지난 영상 목록 (HTML). 이번 실행의 영상은 빼고 최신 순."""
    past = [e for e in entries if e.tag != current_tag]
    if not past:
        return ""
    items = []
    for entry in past:
        thumb = f'<img loading=lazy src="{html.escape(entry.thumb_url)}" alt="">' if entry.thumb_url else ""
        if entry.long_url:
            player = f'<video controls preload=none src="{html.escape(entry.long_url)}"></video>'
        elif entry.short_urls:  # 숏츠 전용 영상
            player = f'<video class=short controls preload=none src="{html.escape(entry.short_urls[0])}"></video>'
        else:
            player = ""
        links = [f'<a href="{html.escape(entry.page_url)}">보관 페이지</a>'] if entry.page_url else []
        if entry.long_url:
            links.append(f'<a href="{html.escape(entry.long_url)}">롱폼 받기</a>')
        links += [f'<a href="{html.escape(url)}">숏폼 {i}</a>' for i, url in enumerate(entry.short_urls, 1)]
        links += [f'<a href="{html.escape(url)}">{html.escape(label)}</a>' for label, url in entry.extras]
        items.append(
            f"<details class=past><summary>{thumb}<span><b>{html.escape(entry.title)}</b>"
            f"<small>{html.escape(entry.published_at[:10])}</small></span></summary>"
            f"{player}<p>{' · '.join(links)}</p></details>"
        )
    return f"<h2>지난 영상 ({len(past)}개)</h2>" + "".join(items)


TOKEN_STORAGE_KEY = "inia_ko_short_token"
DISPATCH_WORKFLOW = "make-video.yml"
DISPATCH_REF = "main"

_FORM_SCRIPT = r"""
(function () {
  var KEY = __KEY__, API = __API__, ISSUE = __ISSUE__, PREFIX = __PREFIX__, NOTE = __NOTE__, RUNS = __RUNS__;
  var form = document.getElementById("ko-form"), input = document.getElementById("ko-topic");
  var status = document.getElementById("ko-status"), setup = document.getElementById("ko-setup");
  var tokenInput = document.getElementById("ko-token"), forget = document.getElementById("ko-forget");
  function getToken() { try { return localStorage.getItem(KEY) || ""; } catch (e) { return ""; } }
  function setToken(v) { try { if (v) localStorage.setItem(KEY, v); else localStorage.removeItem(KEY); } catch (e) {} }
  function refresh() {
    var has = !!getToken();
    setup.hidden = has;
    forget.hidden = !has;
  }
  function say(text, link) {
    status.textContent = text;
    if (link) {
      var a = document.createElement("a");
      a.href = link; a.target = "_blank"; a.rel = "noopener"; a.textContent = " 진행 상황 보기";
      status.appendChild(a);
    }
  }
  document.getElementById("ko-save").addEventListener("click", function () {
    var v = tokenInput.value.trim();
    if (!v) { say("열쇠를 붙여 넣어 주세요."); return; }
    setToken(v); tokenInput.value = ""; refresh(); say("열쇠를 이 브라우저에 저장했어요. 이제 주제를 적고 만들기를 누르세요.");
  });
  forget.addEventListener("click", function () { setToken(""); refresh(); say("이 브라우저에서 열쇠를 지웠어요."); });
  document.getElementById("ko-issue").addEventListener("click", function (event) {
    event.preventDefault();
    var topic = input.value.trim();
    if (!topic) { say("주제를 먼저 적어 주세요."); return; }
    var params = new URLSearchParams({ title: PREFIX + topic, body: NOTE });
    window.open(ISSUE + "?" + params.toString(), "_blank", "noopener");
  });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var topic = input.value.trim(), token = getToken();
    if (!topic) return;
    if (!token) { say("먼저 아래에 GitHub 열쇠를 한 번 저장해 주세요."); setup.hidden = false; return; }
    var button = form.querySelector("button"); button.disabled = true; say("요청 보내는 중…");
    fetch(API, {
      method: "POST",
      headers: { "Accept": "application/vnd.github+json", "Authorization": "Bearer " + token,
                 "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json" },
      body: JSON.stringify({ ref: __REF__, inputs: { mock: "false", quick: "false", placeholder_images: "false",
                                                      publish_web: "true", topic: "", ko_topic: topic, minutes: "" } })
    }).then(function (res) {
      if (res.status === 204) {
        input.value = "";
        say("만들기 시작했어요: \u201c" + topic + "\u201d. 약 15~25분 뒤 이 페이지를 새로고침하면 올라와 있어요.", RUNS);
      } else if (res.status === 401) {
        say("열쇠가 맞지 않거나 기한이 지났어요. 열쇠를 지우고 새로 저장해 주세요.");
      } else if (res.status === 403 || res.status === 404) {
        say("이 열쇠로는 영상 만들기를 시작할 수 없어요. 열쇠 권한에서 Actions를 '읽기와 쓰기'로 골랐는지 확인해 주세요. (오류 " + res.status + ")");
      } else {
        say("요청이 실패했어요 (오류 " + res.status + "). 잠시 뒤 다시 눌러 주세요.");
      }
    }).catch(function () {
      say("인터넷 연결 문제로 요청을 보내지 못했어요. 잠시 뒤 다시 눌러 주세요.");
    }).then(function () { button.disabled = false; });
  });
  refresh();
})();
"""


def topic_form_section(repo: str | None) -> str:
    """한국어 숏츠 주제 입력칸. '만들기'를 누르면 페이지가 GitHub API로 워크플로를 바로 실행한다.
    공개 페이지에 키를 둘 수 없으므로, 저장소 주인이 만든 GitHub 열쇠(토큰)를 그 사람의 브라우저
    (localStorage)에만 저장해 쓴다. 열쇠가 없는 기기에서는 GitHub 이슈로 만드는 방법도 남겨 둔다."""
    if not repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return ""
    values = {
        "__KEY__": TOKEN_STORAGE_KEY,
        "__API__": f"https://api.github.com/repos/{repo}/actions/workflows/{DISPATCH_WORKFLOW}/dispatches",
        "__ISSUE__": f"https://github.com/{repo}/issues/new",
        "__PREFIX__": KO_SHORT_ISSUE_PREFIX + " ",
        "__NOTE__": "이 이슈를 등록하면 제목의 주제로 한국어 숏츠(30~60초)를 만듭니다. 저장소 주인이 등록한 이슈만 실행됩니다.",
        "__RUNS__": f"https://github.com/{repo}/actions/workflows/{DISPATCH_WORKFLOW}",
        "__REF__": DISPATCH_REF,
    }
    script = _FORM_SCRIPT
    for placeholder, value in values.items():
        # json.dumps 결과를 <script> 안에 넣으므로 "</"가 태그를 닫지 않게 막는다
        script = script.replace(placeholder, json.dumps(value, ensure_ascii=False).replace("</", "<\\/"))
    token_url = "https://github.com/settings/personal-access-tokens/new"
    return f"""<section class=make><h2>한국어 숏츠 만들기</h2>
<form id=ko-form><input id=ko-topic maxlength=100 required placeholder="예: 편의점 알바 첫 출근 꿀팁" aria-label="숏츠 주제">
<button type=submit>만들기</button></form>
<p id=ko-status class=meta role=status aria-live=polite></p>
<div id=ko-setup class=meta hidden>
<p><b>처음 한 번만:</b> 이 브라우저에 GitHub 열쇠(토큰)를 저장하면, 만들기를 누를 때 바로 시작돼요.
열쇠는 이 브라우저에만 저장되고 저장소나 웹페이지에는 올라가지 않아요.</p>
<ol>
<li><a href="{html.escape(token_url)}" target=_blank rel=noopener>GitHub 열쇠 만들기</a>를 엽니다 (Fine-grained token).</li>
<li>Repository access는 <b>Only select repositories</b>에서 <code>{html.escape(repo)}</code> 하나만 고릅니다.</li>
<li>Permissions의 Repository permissions에서 <b>Actions</b>만 <b>Read and write</b>로 바꾸고 만듭니다.</li>
<li>만들어진 열쇠를 아래에 붙여 넣고 저장합니다.</li>
</ol>
<input id=ko-token type=password autocomplete=off placeholder="github_pat_..." aria-label="GitHub 열쇠">
<button type=button id=ko-save>저장</button>
</div>
<p class=meta>열쇠가 없는 기기에서는 <a href="#" id=ko-issue>GitHub 이슈로 만들기</a>
<button type=button id=ko-forget hidden>이 브라우저에서 열쇠 지우기</button></p>
<script>{script}</script></section>"""


def latest_episode(episodes_dir: Path) -> Path | None:
    candidates = [p for p in episodes_dir.iterdir() if (p / "episode.json").exists()] if episodes_dir.exists() else []
    return max(candidates, key=lambda p: (p / "episode.json").stat().st_mtime, default=None)


def episode_detail(episode_dir: Path, out_dir: Path, llm: Any = None,
                   on_usage: Callable[[Any], None] | None = None) -> tuple[str, bool, str]:
    """이번 실행 에피소드의 자세한 내용 (영상, 대본, 리서치 사실). (페이지 제목, 한국어 숏츠인지, HTML)을 돌려준다.
    영상 파일은 out_dir로 복사한다."""
    data = json.loads((episode_dir / "episode.json").read_text(encoding="utf-8"))
    korean = data.get("language") == "ko"
    short_only = data.get("video_format") == "short"
    title_en = data.get("title") or data.get("job_title") or episode_dir.name
    description_en = data.get("description") or ""
    facts = data.get("facts") or []
    chapters = data.get("chapters") or []
    sentences_en = [s.get("text", "") for c in chapters for s in c.get("sentences") or []]
    chapter_titles_en = [c.get("title", "") for c in chapters]

    # 페이지는 한국어로 보여 준다: [제목, 설명, 챕터 제목들, 대본 문장들, 사실들]을 한 번에 번역
    originals = [title_en, description_en, *chapter_titles_en, *sentences_en, *[f.get("claim", "") for f in facts]]
    # 한국어로 만든 영상은 번역하지 않는다
    translated = translate_texts(llm, originals, on_usage) if llm is not None and not korean else originals
    it = iter(translated)
    title, description = next(it), next(it)
    chapter_titles = [next(it) for _ in chapter_titles_en]
    sentences = [next(it) for _ in sentences_en]
    claims = [next(it) for _ in facts]

    meta = html.escape(episode_dir.name) if korean else f"원제: {html.escape(title_en)}<br>{html.escape(episode_dir.name)}"
    if short_only:
        meta = f"주제: {html.escape(str(data.get('job_title') or ''))}<br>{meta}"
    parts: list[str] = [f"<p class=meta>{meta}</p>"]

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
        parts.append(f"<h2>{'숏츠' if short_only else '숏폼'}</h2><div class=shorts>{players}</div>")
    extras = sorted((episode_dir / "renders" / "extras").glob("*")) if (episode_dir / "renders" / "extras").is_dir() else []
    downloads = [(label, rel) for p in extras
                 if (label := extra_label(p.name)) and (rel := copy(p.relative_to(episode_dir).as_posix()))]
    parts.append(downloads_section(downloads))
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
        heading = "대본" if korean else "대본 (한국어 번역)"
        parts.append(f"<h2>{heading}</h2><div class=script>{''.join(blocks)}</div>")
    if facts:
        items = "".join(
            f"<li><b>{html.escape(CATEGORY_KO.get(f.get('category', ''), f.get('category', '')))}</b> "
            f"(신뢰도 {html.escape(CONFIDENCE_KO.get(f.get('confidence', ''), f.get('confidence', '')))}) "
            f"{html.escape(claim)}</li>"
            for f, claim in zip(facts, claims)
        )
        parts.append(f"<details><summary>리서치 사실 {len(facts)}개</summary><ul>{items}</ul></details>")
    return title, korean, "\n".join(parts)


# 위쪽 메뉴: (파일 이름, 이름, 한국어 숏츠 페이지인지)
PAGES = (("index.html", "미국 채널", False), ("ko.html", "한국어 숏츠", True))
# AI 영상 클립 시험 결과 (scripts/ai_clip_test.py, 릴리스 태그 clip-test-<번호>)
CLIP_TEST_PAGE = ("ai.html", "AI 영상 시험")
CLIP_TEST_TAG_PREFIX = "clip-test-"
# 3D 블록 캐릭터 마을 숏츠 (town/, 릴리스 태그 town-<번호>)
TOWN_PAGE = ("town.html", "3D 마을 영상")
TOWN_TAG_PREFIX = "town-"


def load_town_videos(path: Path | None) -> list[dict]:
    """보관된 릴리스 목록에서 마을 숏츠(town-<번호>)만 골라 최신 순으로 돌려준다."""
    if path is None or not path.exists():
        return []
    videos: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        release = json.loads(line)
        tag = str(release.get("tag_name") or "")
        if not tag.startswith(TOWN_TAG_PREFIX):
            continue
        assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets") or []}
        videos.append({
            "tag": tag,
            "title": str(release.get("name") or tag),
            "published_at": str(release.get("published_at") or release.get("created_at") or ""),
            "page_url": str(release.get("html_url") or ""),
            "video_url": assets.get("out.mp4"),
            "captions_url": assets.get("captions.srt"),
        })
    return sorted(videos, key=lambda v: v["published_at"], reverse=True)


def town_section(videos: list[dict]) -> str:
    if not videos:
        return "<h2>3D 마을 영상</h2><p>아직 만들어진 영상이 없습니다.</p>"
    parts = ["<p class=meta>블록 캐릭터가 나오는 \"이 마을에서는…\" 숏츠입니다. 최신 영상이 맨 위에 있습니다.</p>"]
    for v in videos:
        player = (f'<video class=short controls preload=metadata src="{html.escape(v["video_url"])}"></video>'
                  if v["video_url"] else "")
        link = f' · <a href="{html.escape(v["page_url"])}">보관 페이지</a>' if v["page_url"] else ""
        srt = f' · <a href="{html.escape(v["captions_url"])}">자막 파일</a>' if v["captions_url"] else ""
        parts.append(f"<h3>{html.escape(v['title'])}</h3><p class=meta>{html.escape(v['published_at'][:10])}{link}{srt}</p>"
                     f"{player}")
    return "\n".join(parts)


def load_clip_tests(path: Path | None) -> list[dict]:
    """보관된 릴리스 목록(한 줄에 하나씩 JSON)에서 AI 영상 시험만 골라 최신 순으로 돌려준다."""
    if path is None or not path.exists():
        return []
    tests: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        release = json.loads(line)
        tag = str(release.get("tag_name") or "")
        if not tag.startswith(CLIP_TEST_TAG_PREFIX):
            continue
        assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets") or []}
        tests.append({
            "tag": tag,
            "title": str(release.get("name") or tag),
            "notes": str(release.get("body") or ""),
            "published_at": str(release.get("published_at") or release.get("created_at") or ""),
            "page_url": str(release.get("html_url") or ""),
            "video_url": assets.get("ai_clip_test.mp4"),
            "images": [url for name, url in sorted(assets.items()) if name and name.endswith(".png")],
        })
    return sorted(tests, key=lambda t: t["published_at"], reverse=True)


def clip_tests_section(tests: list[dict]) -> str:
    if not tests:
        return "<h2>AI 영상 시험</h2><p>아직 시험 영상이 없습니다.</p>"
    parts = ["<h2>AI 영상 시험</h2><p class=meta>장면 이미지를 AI 영상 모델로 움직여 이어 붙인 시험 영상입니다.</p>"]
    for t in tests:
        player = (f'<video class=short controls preload=metadata src="{html.escape(t["video_url"])}"></video>'
                  if t["video_url"] else "")
        pics = "".join(f'<a href="{html.escape(u)}"><img class=thumb src="{html.escape(u)}" alt="장면 이미지"></a>'
                       for u in t["images"])
        link = f' · <a href="{html.escape(t["page_url"])}">보관 페이지</a>' if t["page_url"] else ""
        notes = f"<p class=meta>{html.escape(t['notes'])}</p>" if t["notes"] else ""
        parts.append(f"<h3>{html.escape(t['title'])}</h3><p class=meta>{html.escape(t['published_at'][:10])}{link}</p>"
                     f"{notes}{player}<div class=thumbs>{pics}</div>")
    return "\n".join(parts)


def is_korean_release(tag: str) -> bool:
    """릴리스 태그로 한국어 숏츠인지 본다 (ep-<날짜>_ko-short-<해시>-r<번호>)."""
    return "_ko-short-" in tag


def nav_bar(active: str, has_usage: bool, has_archive: bool) -> str:
    tabs = [(name, label) for name, label, _ in PAGES] + [CLIP_TEST_PAGE, TOWN_PAGE]
    links = [f'<a href="{name}"{" class=on aria-current=page" if name == active else ""}>{label}</a>'
             for name, label in tabs]
    anchors = []
    if has_usage:
        anchors.append('<a href="#usage">사용량</a>')
    if has_archive:
        anchors.append('<a href="#archive">지난 영상</a>')
    extra = f"<span class=sub>{''.join(anchors)}</span>" if anchors else ""
    return f"<nav class=top><span class=tabs>{''.join(links)}</span>{extra}</nav>"


def latest_release_section(entry: Any) -> str:
    """이번 실행에서 만들지 않은 채널은 보관된 최신 영상을 보여 준다."""
    if entry.long_url:
        player = f'<video controls preload=metadata src="{html.escape(entry.long_url)}"></video>'
    elif entry.short_urls:
        player = f'<video class=short controls preload=metadata src="{html.escape(entry.short_urls[0])}"></video>'
    else:
        player = ""
    link = f' · <a href="{html.escape(entry.page_url)}">보관 페이지</a>' if entry.page_url else ""
    downloads = downloads_section([(label, url) for label, url in entry.extras])
    return (f"<h2>최신 영상</h2><p class=meta>{html.escape(entry.title)} · "
            f"{html.escape(entry.published_at[:10])}{link}</p>{player}{downloads}")


def downloads_section(items: list[tuple[str, str]]) -> str:
    """직접 편집용 파일 내려받기 링크 (음성만, 자막·음성 없는 영상, 자막 파일)."""
    if not items:
        return ""
    links = "".join(f'<li><a href="{html.escape(url)}" download>{html.escape(label)}</a></li>' for label, url in items)
    return ("<h2>따로 받기 (직접 편집용)</h2><ul class=downloads>" + links + "</ul>"
            "<p class=meta>자막 파일(.srt)은 메모장이나 캡컷 같은 편집 앱에서 고칠 수 있고, "
            "자막·음성 없는 영상에 음성과 고친 자막을 얹으면 됩니다.</p>")


def build(out_dir: Path, episodes_dir: Path = REPO_ROOT / "episodes", llm: Any = None,
          on_usage: Callable[[Any], None] | None = None,
          usage: Callable[[str], str] | None = None, archive: list[Any] | None = None,
          current_tag: str | None = None, form_html: str = "", clip_tests: list[dict] | None = None,
          town_videos: list[dict] | None = None) -> Path:
    """미국 채널(index.html)과 한국어 숏츠(ko.html) 두 페이지를 만든다. 위쪽 메뉴로 오간다.

    이번 실행 에피소드는 그 언어 페이지에 자세히 싣고, 다른 페이지는 보관된(Releases) 최신 영상을 싣는다.
    usage: 에피소드 id를 받아 사용량 섹션 HTML을 돌려주는 함수 (없으면 싣지 않는다).
    archive: 보관된 영상 목록 (load_archive 결과). current_tag: 이번 실행 릴리스 태그.
    form_html: 숏츠 주제 입력칸 (topic_form_section), 한국어 숏츠 페이지 맨 위에 싣는다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    episode_dir = latest_episode(episodes_dir)
    detail: tuple[str, bool, str] | None = None
    if episode_dir is not None:
        detail = episode_detail(episode_dir, out_dir, llm, on_usage)
    usage_html = usage(episode_dir.name) if usage and episode_dir is not None else ""
    if usage_html:
        usage_html = usage_html.replace("<h2>사용량</h2>", "<h2 id=usage>사용량</h2>", 1)
    entries = [e for e in (archive or []) if e.tag != current_tag]

    for name, label, korean in PAGES:
        mine = [e for e in entries if is_korean_release(e.tag) == korean]
        parts: list[str] = []
        if korean and form_html:
            parts.append(form_html)
        if detail is not None and detail[1] == korean:
            title, body = detail[0], detail[2]
        elif mine:
            title, body = label, latest_release_section(mine[0])
            mine = mine[1:]
        else:
            title, body = label, "<p>아직 만들어진 영상이 없습니다.</p>"
        parts.append(body)
        past = archive_section(mine)
        if usage_html:
            parts.append(usage_html)
        if past:
            parts.append(past.replace("<h2>", "<h2 id=archive>", 1))
        nav = nav_bar(name, bool(usage_html), bool(past))
        (out_dir / name).write_text(_page(title, "\n".join(parts), nav), encoding="utf-8")
    clip_name, clip_label = CLIP_TEST_PAGE
    (out_dir / clip_name).write_text(
        _page(clip_label, clip_tests_section(clip_tests or []), nav_bar(clip_name, False, False)), encoding="utf-8")
    town_name, town_label = TOWN_PAGE
    (out_dir / town_name).write_text(
        _page(town_label, town_section(town_videos or []), nav_bar(town_name, False, False)), encoding="utf-8")
    logger.info("페이지 생성: %s (%s)", out_dir, episode_dir.name if episode_dir else "에피소드 없음")
    return out_dir / "index.html"


def _page(title: str, body: str, nav: str = "") -> str:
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
.thumbs {{ display:flex; gap:8px; flex-wrap:wrap; margin-top:8px; }}
img.thumb {{ width:96px; aspect-ratio:9/16; object-fit:cover; }}
pre {{ white-space:pre-wrap; font-family:inherit; }}
h3 {{ font-size:1rem; margin:1.2rem 0 .3rem; }}
.script p {{ margin:.3rem 0; }}
.table {{ overflow-x:auto; }}
table {{ border-collapse:collapse; width:100%; font-size:.9rem; }}
th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid #8884; vertical-align:top; }}
.quotas {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(220px, 1fr)); gap:10px; }}
.quota {{ border:1px solid #8884; border-radius:8px; padding:10px 12px; }}
.qtitle {{ font-weight:600; }} .qnum {{ margin:.2rem 0; }}
.quota small {{ color:var(--muted); }}
meter {{ display:block; width:100%; height:10px; }}
details.past {{ border:1px solid #8884; border-radius:8px; padding:8px 10px; margin:8px 0; }}
details.past summary {{ display:flex; gap:10px; align-items:center; cursor:pointer; }}
details.past summary img {{ width:96px; aspect-ratio:16/9; object-fit:cover; border-radius:4px; flex:none; }}
details.past summary span {{ display:flex; flex-direction:column; min-width:0; }}
details.past small {{ color:var(--muted); }}
details.past video {{ margin-top:8px; }}
.downloads li {{ margin:.3rem 0; }}
.make {{ border:1px solid #8884; border-radius:8px; padding:4px 12px 8px; }}
.make h2 {{ margin-top:.8rem; }}
#ko-form {{ display:flex; gap:8px; flex-wrap:wrap; }}
#ko-form input {{ flex:1 1 220px; min-width:0; font-size:1rem; padding:8px 10px; border-radius:6px;
  border:1px solid #8888; background:transparent; color:inherit; }}
#ko-form button {{ font-size:1rem; padding:8px 16px; border-radius:6px; border:0; background:#3b82f6; color:#fff; }}
a {{ color:#3b82f6; }}
nav.top {{ position:sticky; top:0; z-index:10; display:flex; flex-wrap:wrap; gap:6px 14px; align-items:center;
  justify-content:space-between; margin:-16px -16px 8px; padding:10px 16px; background:var(--bg);
  border-bottom:1px solid #8884; }}
nav.top .tabs {{ display:flex; gap:6px; }}
nav.top .tabs a {{ padding:6px 12px; border-radius:999px; text-decoration:none; color:inherit; border:1px solid #8886; }}
nav.top .tabs a.on {{ background:#3b82f6; border-color:#3b82f6; color:#fff; }}
nav.top .sub {{ display:flex; gap:12px; font-size:.9rem; }}
h2[id] {{ scroll-margin-top:64px; }}
</style></head>
<body>{nav}<h1>{html.escape(title)}</h1>
{body}
</body></html>
"""


def main(out_dir: Path, usage_history: Path | None = None, archive: Path | None = None,
         current_tag: str | None = None, repo: str | None = None) -> None:
    import yaml

    from pipeline.clients import get_client
    from pipeline.clients.quota import fetch_live_quotas
    from pipeline.core.costs import CostRecorder
    from pipeline.core.db import init_db
    from pipeline.core.settings import load_settings
    from scripts.release_episode import load_archive
    from scripts.usage_log import episode_usage, export_costs, load_history, row_key, summarize

    settings = load_settings()
    llm = get_client("llm", settings)
    episode_dir = latest_episode(REPO_ROOT / "episodes")
    conn = init_db(settings.db_path)
    recorder = CostRecorder(conn, settings.pricing_path, episode_dir.name if episode_dir else "web", "web",
                            enabled=not settings.is_mock("llm"))
    pricing = yaml.safe_load(settings.pricing_path.read_text(encoding="utf-8")) or {}
    free_tiers = pricing.get("free_tiers") or {}

    def usage(episode_id: str) -> str:
        # 누적 파일 + 이번 실행 DB (같은 행은 한 번만)
        history = load_history(usage_history) if usage_history else []
        seen = {row_key(r) for r in history}
        history += [r for r in export_costs(settings.db_path) if row_key(r) not in seen]
        lines = summarize(history, free_tiers, fetch_live_quotas(os.environ))
        return usage_section(lines, episode_usage(history, episode_id))

    try:
        build(out_dir, llm=llm, on_usage=recorder.record_llm, usage=usage,
              archive=load_archive(archive) if archive else [], current_tag=current_tag,
              form_html=topic_form_section(repo), clip_tests=load_clip_tests(archive),
              town_videos=load_town_videos(archive))
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir", nargs="?", type=Path, default=Path("_site"))
    parser.add_argument("--usage-history", type=Path, default=None, help="누적 사용량 파일 (usage-log 브랜치의 costs.jsonl)")
    parser.add_argument("--archive", type=Path, default=None, help="보관된 릴리스 목록 (한 줄에 하나씩 JSON)")
    parser.add_argument("--current-tag", default=None, help="이번 실행 릴리스 태그 (지난 영상 목록에서 뺀다)")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"),
                        help="숏츠 주제 입력칸이 이슈를 열 저장소 (owner/name). 없으면 입력칸을 싣지 않는다")
    args = parser.parse_args()
    main(args.out_dir, args.usage_history, args.archive, args.current_tag, args.repo)
