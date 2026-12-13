from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass

from pipeline.clients.tts import Alignment

logger = logging.getLogger(__name__)


@dataclass
class Span:
    start: float
    end: float


def _normalize_char(ch: str) -> str:
    """비교용 정규화: 악센트 제거, 소문자, 영숫자만 남긴다 (공백/구두점/따옴표 차이 무시)."""
    decomposed = unicodedata.normalize("NFKD", ch)
    return "".join(c.lower() for c in decomposed if c.isalnum())


def _normalize_text(text: str) -> str:
    return "".join(_normalize_char(ch) for ch in text)


def sentence_spans(sentence_texts: list[str], alignment: Alignment) -> list[Span]:
    """챕터 하나의 문자 단위 정렬을 문장 단위 (start, end)로 바꾼다 (챕터 기준 초).

    문장 텍스트를 정렬 문자열 안에서 앞에서부터 차례로 찾는다. 찾지 못한 문장은
    남은 구간을 글자 수 비례로 나눠 추정한다. 결과 구간은 빈틈 없이 이어 붙인다:
    첫 문장은 0에서 시작하고, 각 문장은 다음 문장의 시작에서, 마지막 문장은 오디오 끝에서 끝난다.
    """
    stream: list[str] = []
    index_map: list[int] = []
    for i, ch in enumerate(alignment.chars):
        for norm in _normalize_char(ch):
            stream.append(norm)
            index_map.append(i)
    haystack = "".join(stream)

    starts: list[float | None] = []
    cursor = 0
    for text in sentence_texts:
        needle = _normalize_text(text)
        pos = haystack.find(needle, cursor) if needle else -1
        if pos < 0:
            logger.warning("정렬에서 문장을 찾지 못해 길이 비례로 추정: %r", text[:60])
            starts.append(None)
            cursor += len(needle)
            continue
        starts.append(alignment.starts[index_map[pos]])
        cursor = pos + len(needle)

    if not starts:
        return []
    resolved = _fill_missing_starts(starts, sentence_texts, alignment.duration)
    resolved[0] = 0.0
    spans = [
        Span(start=resolved[i], end=resolved[i + 1] if i + 1 < len(resolved) else alignment.duration)
        for i in range(len(resolved))
    ]
    validate_monotonic(spans)
    return spans


def _fill_missing_starts(
    starts: list[float | None], texts: list[str], duration: float
) -> list[float]:
    """None인 시작 시각을 앞뒤로 찾은 시각 사이에서 글자 수 비례로 채운다."""
    result: list[float] = []
    n = len(starts)
    i = 0
    while i < n:
        if starts[i] is not None:
            result.append(float(starts[i]))  # type: ignore[arg-type]
            i += 1
            continue
        j = i
        while j < n and starts[j] is None:
            j += 1
        left = result[-1] if result else 0.0
        left_len = len(_normalize_text(texts[i - 1])) if i > 0 else 0
        right = float(starts[j]) if j < n else duration  # type: ignore[arg-type]
        weights = [left_len] + [len(_normalize_text(texts[k])) or 1 for k in range(i, j)]
        total = sum(weights) or 1
        acc = left_len
        for k in range(i, j):
            result.append(left + (right - left) * acc / total)
            acc += weights[k - i + 1]
        i = j
    return result


def validate_monotonic(spans: list[Span], min_length: float = 0.0) -> None:
    """각 구간이 start < end이고, 앞 구간보다 뒤에서 시작하는지 확인한다."""
    previous_end = 0.0
    for index, span in enumerate(spans):
        if span.end <= span.start + min_length:
            raise ValueError(f"문장 {index}: 길이가 0 이하인 구간 ({span.start:.3f}~{span.end:.3f})")
        if span.start < previous_end - 1e-6:
            raise ValueError(
                f"문장 {index}: 시작 {span.start:.3f}가 이전 끝 {previous_end:.3f}보다 앞섬"
            )
        previous_end = span.end
