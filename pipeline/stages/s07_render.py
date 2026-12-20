from __future__ import annotations

import json
import logging
import random
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from pipeline.clients.llm import NO_COMPANY
from pipeline.clients.tts import tts_cost_key
from pipeline.core.costs import CostRecorder
from pipeline.core.media import concat_audio, probe_duration, trim_audio
from pipeline.core.subtitles import subtitle_cues, to_srt
from pipeline.core.script_rules import has_first_person
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Chapter, Episode, Sentence, ShortClip
from pipeline.schemas.llm_outputs import ShortHookOutput
from pipeline.stages.base import Clients, cost_recorder, execute_stage, resolve_client
from pipeline.stages.cli import stage_app
from pipeline.stages.render_helpers import (
    build_landscape_props,
    build_shorts_props,
    build_vertical_episode_props,
    episode_relative_to_repo,
    render_composition,
)

STAGE = "s07_render"
FPS = 30
MIN_CHAPTER_SECONDS = 10
MIN_YOUTUBE_CHAPTERS = 3
LENGTH_TOLERANCE = 0.3
DURATION_MISMATCH_SECONDS = 1.0
LONG_URL_PLACEHOLDER = "{LONG_URL}"
CHAPTERS_HEADER = "Chapters:"
HOOK_ATTEMPTS = 2
SHORT_ONLY_ID = "short_1"
SHORT_MAX_SECONDS = 60  # 숏츠 전용 에피소드 목표 상한 (넘으면 경고만)

logger = logging.getLogger(__name__)


# ---------- 챕터 타임스탬프 ----------


def format_timestamp(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def chapter_timestamps(
    chapters: list[tuple[str, float]], total_duration: float, min_seconds: float = MIN_CHAPTER_SECONDS
) -> list[str]:
    """유튜브 챕터 규칙에 맞춘 "m:ss 제목" 줄 목록. 첫 줄은 0:00, 챕터는 min_seconds 이상.

    너무 짧은 챕터는 앞 챕터에 합친다 (첫 챕터가 짧으면 다음 챕터를 첫 챕터에 합친다).
    챕터가 3개 미만이 되면 유튜브가 챕터로 인식하지 않으므로 빈 목록을 돌려준다."""
    kept = [[title, start] for title, start in chapters]
    if not kept:
        return []
    kept[0][1] = 0.0

    while len(kept) > 1:
        lengths = [
            (kept[i + 1][1] if i + 1 < len(kept) else total_duration) - kept[i][1]
            for i in range(len(kept))
        ]
        short = next((i for i, length in enumerate(lengths) if length < min_seconds), None)
        if short is None:
            break
        del kept[1 if short == 0 else short]

    if len(kept) < MIN_YOUTUBE_CHAPTERS:
        return []
    return [f"{format_timestamp(start)} {title}" for title, start in kept]


def with_chapter_block(description: str | None, lines: list[str]) -> str:
    base = (description or "").split(f"\n\n{CHAPTERS_HEADER}\n")[0].rstrip()
    if not lines:
        return base
    return f"{base}\n\n{CHAPTERS_HEADER}\n" + "\n".join(lines)


# ---------- 숏폼 선택 ----------


@dataclass
class Bundle:
    type: str
    sentences: list[Sentence]

    @property
    def duration(self) -> float:
        return (self.sentences[-1].end or 0.0) - (self.sentences[0].start or 0.0)


def candidate_bundles(chapters: list[Chapter]) -> list[Bundle]:
    """short_candidate 문장부터, 같은 챕터 안에서 다음 후보 문장 직전까지를 한 묶음으로 본다."""
    bundles: list[Bundle] = []
    for chapter in chapters:
        current: Bundle | None = None
        for sentence in chapter.sentences:
            if sentence.short_candidate:
                if current:
                    bundles.append(current)
                current = Bundle(sentence.short_candidate, [sentence])
            elif current:
                current.sentences.append(sentence)
        if current:
            bundles.append(current)
    return bundles


def trim_bundle(bundle: Bundle, max_seconds: float) -> Bundle:
    """묶음 길이가 max_seconds를 넘으면 앞에서부터 들어가는 문장까지만 남긴다 (최소 1문장)."""
    start = bundle.sentences[0].start or 0.0
    kept = [bundle.sentences[0]]
    for sentence in bundle.sentences[1:]:
        if (sentence.end or 0.0) - start > max_seconds:
            break
        kept.append(sentence)
    return Bundle(bundle.type, kept)


def select_bundles(
    bundles: list[Bundle], type_weights: dict[str, float], count: int, rng: random.Random
) -> list[Bundle]:
    """유형별로 모은 뒤 type_weights로 유형을 가중 무작위로 뽑는다 (가능하면 유형이 겹치지 않게)."""
    by_type: dict[str, list[Bundle]] = {}
    for bundle in bundles:
        by_type.setdefault(bundle.type, []).append(bundle)

    chosen: list[Bundle] = []
    remaining = {t: list(bs) for t, bs in by_type.items()}
    while len(chosen) < count and any(remaining.values()):
        used_types = {b.type for b in chosen}
        pool = [t for t, bs in remaining.items() if bs and t not in used_types] or [
            t for t, bs in remaining.items() if bs
        ]
        weights = [float(type_weights.get(t, 1.0)) for t in pool]
        if sum(weights) <= 0:
            weights = [1.0] * len(pool)
        short_type = rng.choices(pool, weights=weights, k=1)[0]
        bundle = rng.choice(remaining[short_type])
        remaining[short_type].remove(bundle)
        chosen.append(bundle)
    return chosen


def _chapter_of(episode: Episode, sentence_id: str) -> Chapter:
    for chapter in episode.chapters:
        if any(s.id == sentence_id for s in chapter.sentences):
            return chapter
    raise KeyError(sentence_id)


def _hook_ok(hook: str, banned: list[str]) -> bool:
    folded = hook.casefold()
    return bool(hook.strip()) and not has_first_person(hook) and not any(
        w.casefold() in folded for w in banned
    )


# ---------- 단계 ----------


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    llm = resolve_client("llm", settings, clients)
    tts = resolve_client("tts", settings, clients)
    config = settings.config
    models = config.get("models", {})
    shorts_cfg = config.get("shorts", {})
    target_minutes = float(config.get("script", {}).get("target_minutes", 12))
    banned = list(settings.rules.get("banned_title_words", []))
    repo_root = settings.repo_root

    def check_length(path: Path, expected: float) -> float:
        actual = probe_duration(path)
        if abs(actual - expected) > DURATION_MISMATCH_SECONDS:
            logger.warning("%s 길이 %.1f초가 예상 %.1f초와 다름", path.name, actual, expected)
        return actual

    def render_long(episode: Episode, ep_dir: Path) -> None:
        out = ep_dir / "renders" / "long.mp4"
        render_composition("Landscape", build_landscape_props(episode, repo_root, FPS), out, repo_root,
                           log_path=ep_dir / "logs" / "render_long.log")
        actual = check_length(out, episode.total_duration())
        target = target_minutes * 60
        if abs(actual - target) > target * LENGTH_TOLERANCE:
            logger.warning("롱폼 길이 %.1f분이 목표 %.0f분의 ±%d%% 밖", actual / 60, target_minutes,
                           int(LENGTH_TOLERANCE * 100))

        lines = chapter_timestamps(
            [(c.title, c.sentences[0].start or 0.0) for c in episode.chapters if c.sentences], actual
        )
        if not lines:
            logger.warning("유효한 챕터가 3개 미만이라 설명문에 타임스탬프를 넣지 않음")
        episode.description = with_chapter_block(episode.description, lines)

    def write_hook(episode: Episode, bundle: Bundle, costs: CostRecorder) -> ShortHookOutput | None:
        variables = {
            "topic_slug": episode.topic_slug,
            "job_title": episode.job_title,
            "company": episode.company or NO_COMPANY,
            "short_type": bundle.type,
            "context_sentences_json": json.dumps(
                [{"id": s.id, "text": s.text} for s in bundle.sentences], ensure_ascii=False, indent=2
            ),
        }
        for _ in range(HOOK_ATTEMPTS):
            raw = llm.complete_json("shorts", variables, ShortHookOutput, model=models.get("llm"))
            costs.record_llm(getattr(llm, "last_usage", None))
            result = ShortHookOutput.model_validate(raw)
            if _hook_ok(result.hook, banned):
                if LONG_URL_PLACEHOLDER not in result.caption:
                    result.caption = f"{result.caption.rstrip()} {LONG_URL_PLACEHOLDER}"
                return result
            logger.warning("훅 규칙 위반(1인칭/금지어/빈 문장), 다시 요청: %r", result.hook)
        return None

    def render_shorts(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        llm_costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        tts_costs = cost_recorder(conn, settings, episode, STAGE, "tts")
        pin = getattr(tts, "pin", None)
        if pin and episode.tts_provider:
            pin(episode.tts_provider)  # 훅도 본편과 같은 목소리로
        bundles = [trim_bundle(b, float(shorts_cfg.get("max_seconds", 50)))
                   for b in candidate_bundles(episode.chapters)]
        if not bundles:
            logger.warning("short_candidate 문장이 없어 숏폼을 만들지 않음")
            episode.shorts = []
            return

        selected = select_bundles(bundles, shorts_cfg.get("type_weights", {}),
                                  int(shorts_cfg.get("count", 2)), random.Random(episode.id))
        shorts: list[ShortClip] = []
        for bundle in selected:
            hook = write_hook(episode, bundle, llm_costs)
            if hook is None:
                logger.warning("훅을 만들지 못해 숏폼 건너뜀: %s", bundle.sentences[0].id)
                continue
            index = len(shorts) + 1
            short = ShortClip(id=f"short_{index}", type=bundle.type, hook=hook.hook,  # type: ignore[arg-type]
                              sentence_ids=[s.id for s in bundle.sentences], caption=hook.caption)

            hook_rel = f"audio/{short.id}_hook.mp3"
            alignment = tts.synthesize(short.hook, ep_dir / hook_rel,
                                       str(models.get("tts_voice_id") or ""), str(models.get("tts_model") or ""))
            provider, model = tts_cost_key(tts, str(models.get("tts_model") or ""))
            tts_costs.record(provider, model, "chars", len(short.hook))

            chapter = _chapter_of(episode, bundle.sentences[0].id)
            chapter_offset = chapter.sentences[0].start or 0.0
            body_rel = f"audio/{short.id}_body.mp3"
            trim_audio(ep_dir / (chapter.audio_path or ""),
                       (bundle.sentences[0].start or 0.0) - chapter_offset,
                       (bundle.sentences[-1].end or 0.0) - chapter_offset,
                       ep_dir / body_rel)

            props = build_shorts_props(
                short, episode, repo_root,
                hook_audio_relpath=episode_relative_to_repo(episode, hook_rel),
                hook_duration=alignment.duration,
                audio_tracks=[{"path": episode_relative_to_repo(episode, body_rel), "offset": 0}],
                fps=FPS,
            )
            out = ep_dir / "renders" / f"{short.id}.mp4"
            render_composition("Vertical", props, out, repo_root,
                               log_path=ep_dir / "logs" / f"render_{short.id}.log")
            check_length(out, alignment.duration + bundle.duration)
            short.render_path = out.relative_to(ep_dir).as_posix()
            shorts.append(short)

        episode.shorts = shorts
        logger.info("숏폼 %d개 렌더 완료: %s", len(shorts), ", ".join(s.type for s in shorts))

    def render_short_only(episode: Episode, ep_dir: Path) -> None:
        """숏츠 전용 에피소드: 대본 전체를 세로 영상 하나로 렌더한다 (롱폼, 훅 없음)."""
        short = ShortClip(id=SHORT_ONLY_ID, type="tip", hook="",
                          sentence_ids=[s.id for s in episode.all_sentences()],
                          caption=episode.description or "")
        out = ep_dir / "renders" / f"{short.id}.mp4"
        render_composition("Vertical", build_vertical_episode_props(episode, repo_root, FPS), out, repo_root,
                           log_path=ep_dir / "logs" / f"render_{short.id}.log")
        actual = check_length(out, episode.total_duration())
        if actual > SHORT_MAX_SECONDS:
            logger.warning("숏츠 길이 %.1f초가 %d초를 넘음", actual, SHORT_MAX_SECONDS)
        short.render_path = out.relative_to(ep_dir).as_posix()
        if (config.get("render") or {}).get("separate_files"):
            short.extras = render_separate_files(episode, ep_dir, short.id)
        episode.shorts = [short]
        logger.info("숏츠 렌더 완료: %.1f초", actual)

    def render_separate_files(episode: Episode, ep_dir: Path, short_id: str) -> dict[str, str]:
        """직접 편집용 파일: 자막·음성 없는 영상, 음성만(mp3), 자막(.srt). 이름이 short_로 시작하지 않게 해서
        웹 페이지/보관 목록이 숏츠 영상으로 착각하지 않게 한다."""
        extras_dir = ep_dir / "renders" / "extras"
        props = build_vertical_episode_props(episode, repo_root, FPS)
        clean = extras_dir / f"clean_{short_id}.mp4"
        render_composition("Vertical", {**props, "audioTracks": [], "hideText": True}, clean, repo_root,
                           log_path=ep_dir / "logs" / f"render_clean_{short_id}.log")
        voice = concat_audio([ep_dir / c.audio_path for c in episode.chapters if c.audio_path and c.sentences],
                             extras_dir / f"voice_{short_id}.mp3")
        srt = extras_dir / f"subtitles_{short_id}.srt"
        srt.write_text(to_srt(subtitle_cues(episode.all_sentences(), int(props["subtitleMaxChars"]), FPS)),
                       encoding="utf-8")
        logger.info("따로 받기 파일 생성: %s, %s, %s", clean.name, voice.name, srt.name)
        return {key: path.relative_to(ep_dir).as_posix()
                for key, path in (("clean", clean), ("voice", voice), ("subtitles", srt))}

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if episode.is_short:
            render_short_only(episode, ep_dir)
            return
        render_long(episode, ep_dir)
        render_shorts(episode, ep_dir, conn)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
