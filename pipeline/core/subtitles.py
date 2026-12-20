"""자막 파일(.srt) 만들기. 화면 자막(video/src/subtitleChunks.ts)과 같은 방식으로 한 줄씩 나누고
같은 시간을 쓴다. 사용자가 자막을 직접 고칠 수 있게 영상과 따로 내려받는 용도."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from pipeline.schemas.episode import Sentence

_BREAK_AFTER = re.compile(r"[,;:.!?—]$")


def split_subtitle(text: str, max_chars: int) -> list[str]:
    """subtitleChunks.ts의 splitSubtitle과 같은 규칙 (바꾸면 둘 다 바꾼다)."""
    words = text.split()
    if not words:
        return []
    total = len(" ".join(words))
    count = max(1, math.ceil(total / max_chars))
    target = total / count

    chunks: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        too_long = len(candidate) > max_chars
        reached_target = len(current) >= target and len(chunks) < count - 1
        if current and (too_long or reached_target):
            chunks.append(current)
            current = word
        else:
            current = candidate
        if _BREAK_AFTER.search(current) and len(current) >= target * 0.6 and len(chunks) < count - 1:
            chunks.append(current)
            current = ""
    if current:
        chunks.append(current)
    return chunks


def _js_round(value: float) -> int:
    """자바스크립트 Math.round와 같게 (.5는 올림)."""
    return math.floor(value + 0.5)


@dataclass
class Cue:
    start: float  # 초
    end: float
    text: str


def subtitle_cues(sentences: list[Sentence], max_chars: int, fps: int = 30, offset: float = 0.0) -> list[Cue]:
    """문장별 시작/끝(초)으로 한 줄 자막 목록을 만든다. 영상과 같은 프레임 반올림을 쓴다."""
    cues: list[Cue] = []
    for sentence in sentences:
        if sentence.start is None or sentence.end is None:
            raise ValueError(f"{sentence.id}에 start/end가 없습니다.")
        seq_from = _js_round((offset + sentence.start) * fps)
        duration = max(1, _js_round((sentence.end - sentence.start) * fps))
        chunks = split_subtitle(sentence.text, max_chars)
        total = sum(len(c) for c in chunks)
        used = 0
        for index, text in enumerate(chunks):
            start = _js_round(used / total * duration)
            used += len(text)
            end = duration if index == len(chunks) - 1 else _js_round(used / total * duration)
            cues.append(Cue((seq_from + start) / fps, (seq_from + end) / fps, text))
    return cues


def _timestamp(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    return "".join(
        f"{i}\n{_timestamp(c.start)} --> {_timestamp(c.end)}\n{c.text}\n\n" for i, c in enumerate(cues, start=1)
    )
