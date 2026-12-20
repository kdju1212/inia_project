from __future__ import annotations

import json
import os
import random
import subprocess
from pathlib import Path

# 샌드박스 등 remotion.media(헤드리스 크롬 다운로드 서버)에 접근할 수 없는 환경을 위한
# 탈출구. 미리 설치된 크로미움 경로를 환경변수로 넘기면 --browser-executable로 전달한다.
# 인터넷 접근이 가능한 일반 환경에서는 비워두면 Remotion이 알아서 내려받는다.
BROWSER_EXECUTABLE_ENV = "REMOTION_BROWSER_EXECUTABLE"

from pipeline.schemas.episode import Episode, ShortClip

_BGM_EXTENSIONS = (".mp3", ".wav", ".m4a")


def episode_relative_to_repo(episode: Episode, episode_relative_path: str) -> str:
    """Chapter.audio_path/Sentence.image_path는 episode_dir 기준 상대경로로 저장된다.
    Remotion은 public-dir(레포 루트)를 기준으로 staticFile()을 해석하므로,
    "episodes/<id>/..." 형태의 레포 루트 기준 상대경로로 바꿔준다."""
    return f"episodes/{episode.id}/{episode_relative_path}"


def _find_bgm(repo_root: Path) -> str | None:
    bgm_dir = repo_root / "data" / "assets" / "bgm"
    if not bgm_dir.is_dir():
        return None
    files = sorted(p for p in bgm_dir.iterdir() if p.suffix.lower() in _BGM_EXTENSIONS)
    if not files:
        return None
    return random.choice(files).relative_to(repo_root).as_posix()


def _watermark_path(repo_root: Path) -> str | None:
    path = repo_root / "data" / "assets" / "watermark.png"
    if path.exists():
        return path.relative_to(repo_root).as_posix()
    return None


def build_landscape_props(episode: Episode, repo_root: Path, fps: int = 30) -> dict:
    """롱폼(Landscape) 렌더용 props. s05_tts/s06_images가 끝나 모든 문장에
    start/end/image_path가 채워진 뒤에만 호출해야 한다."""
    sentences = []
    for sentence in episode.all_sentences():
        if sentence.start is None or sentence.end is None or sentence.image_path is None:
            raise ValueError(
                f"문장 {sentence.id}에 start/end/image_path가 비어 있습니다 "
                "(s05_tts, s06_images가 끝난 뒤에 호출해야 합니다)."
            )
        sentences.append({
            "id": sentence.id,
            "text": sentence.text,
            "start": sentence.start,
            "end": sentence.end,
            "imagePath": episode_relative_to_repo(episode, sentence.image_path),
            "emphasis": sentence.emphasis,
        })

    chapters = []
    audio_tracks = []
    for chapter in episode.chapters:
        if not chapter.sentences:
            continue
        chapters.append({
            "id": chapter.id,
            "title": chapter.title,
            "start": chapter.sentences[0].start,
        })
        if chapter.audio_path:
            audio_tracks.append({
                "path": episode_relative_to_repo(episode, chapter.audio_path),
                "offset": chapter.sentences[0].start,
            })

    return {
        "sentences": sentences,
        "chapters": chapters,
        "audioTracks": audio_tracks,
        "bgmPath": _find_bgm(repo_root),
        "watermarkPath": _watermark_path(repo_root),
        "hook": None,
        "fps": fps,
    }


# 세로 영상 자막 한 줄 최대 글자 수. 한글은 영문보다 폭이 넓어 더 적게 넣는다.
VERTICAL_SUBTITLE_MAX_CHARS = {"en": 30, "ko": 16}


def build_vertical_episode_props(episode: Episode, repo_root: Path, fps: int = 30) -> dict:
    """숏츠 전용 에피소드(video_format="short")를 처음부터 끝까지 세로 영상 하나로 만드는 props.
    훅 화면 없이 바로 본문이 시작한다."""
    props = build_landscape_props(episode, repo_root, fps)
    props["chapters"] = []
    props["subtitleMaxChars"] = VERTICAL_SUBTITLE_MAX_CHARS.get(episode.language, 30)
    return props


def build_shorts_props(
    short: ShortClip,
    episode: Episode,
    repo_root: Path,
    hook_audio_relpath: str,
    hook_duration: float,
    audio_tracks: list[dict] | None = None,
    fps: int = 30,
) -> dict:
    """숏폼(Vertical) 렌더용 props. 선택된 문장들의 시간을 0부터 다시 기준잡는다.
    본문 오디오 트랙(잘라낸 구간 파일 등)은 호출하는 쪽(s07_render)에서 준비해
    audio_tracks로 넘긴다; 여기서는 타이밍/구조 변환만 담당한다."""
    selected = [episode.sentence_by_id(sentence_id) for sentence_id in short.sentence_ids]
    if not selected:
        raise ValueError(f"{short.id}에 선택된 문장이 없습니다.")

    for sentence in selected:
        if sentence.start is None or sentence.end is None or sentence.image_path is None:
            raise ValueError(
                f"문장 {sentence.id}에 start/end/image_path가 비어 있습니다."
            )

    base_start = selected[0].start
    sentences = [
        {
            "id": sentence.id,
            "text": sentence.text,
            "start": sentence.start - base_start,
            "end": sentence.end - base_start,
            "imagePath": episode_relative_to_repo(episode, sentence.image_path),
            "emphasis": sentence.emphasis,
        }
        for sentence in selected
    ]

    return {
        "sentences": sentences,
        "chapters": [],
        "audioTracks": audio_tracks or [],
        "bgmPath": _find_bgm(repo_root),
        "watermarkPath": _watermark_path(repo_root),
        "subtitleMaxChars": VERTICAL_SUBTITLE_MAX_CHARS.get(episode.language, 30),
        "hook": {
            "text": short.hook,
            "audioPath": hook_audio_relpath,
            "duration": hook_duration,
        },
        "fps": fps,
    }


def render_composition(
    composition_id: str,
    props: dict,
    out_path: Path,
    repo_root: Path,
    log_path: Path | None = None,
    browser_executable: str | None = None,
) -> None:
    """`npx remotion render`를 호출해 props를 영상 파일로 렌더한다.

    public-dir을 레포 루트로 지정하므로, props 안의 모든 경로(imagePath, audioPath,
    bgmPath, watermarkPath)는 레포 루트 기준 상대경로여야 한다."""
    video_dir = repo_root / "video"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    props_path = out_path.with_suffix(".props.json")
    props_path.write_text(json.dumps(props), encoding="utf-8")

    cmd = [
        "npx", "remotion", "render", "src/index.ts", composition_id, str(out_path),
        f"--props={props_path}",
        f"--public-dir={repo_root}",
    ]

    browser_executable = browser_executable or os.environ.get(BROWSER_EXECUTABLE_ENV)
    if browser_executable:
        cmd.append(f"--browser-executable={browser_executable}")

    result = subprocess.run(cmd, cwd=video_dir, capture_output=True, text=True)

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            f"$ {' '.join(cmd)}\n\n--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}\n",
            encoding="utf-8",
        )

    if result.returncode != 0:
        raise RuntimeError(
            f"remotion render 실패 (exit {result.returncode}): {composition_id} -> {out_path}\n"
            f"{result.stderr[-2000:]}"
        )
