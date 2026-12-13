from __future__ import annotations

import pytest

from pipeline.clients.tts import Alignment
from pipeline.core.alignment import Span, sentence_spans, validate_monotonic

CHAR_SECONDS = 0.05


def _alignment(spoken: str) -> Alignment:
    chars = list(spoken)
    starts = [i * CHAR_SECONDS for i in range(len(chars))]
    ends = [(i + 1) * CHAR_SECONDS for i in range(len(chars))]
    return Alignment(chars=chars, starts=starts, ends=ends, duration=len(chars) * CHAR_SECONDS)


def _start_of(spoken: str, fragment: str) -> float:
    return spoken.index(fragment) * CHAR_SECONDS


def test_spans_tile_the_chapter_and_match_sentence_starts():
    sentences = ["Welcome to day one.", "Bring water.", "Wear comfortable shoes."]
    spoken = " ".join(sentences)
    spans = sentence_spans(sentences, _alignment(spoken))

    assert spans[0].start == 0.0
    assert spans[1].start == pytest.approx(_start_of(spoken, "Bring"))
    assert spans[2].start == pytest.approx(_start_of(spoken, "Wear"))
    assert spans[0].end == spans[1].start and spans[1].end == spans[2].start
    assert spans[-1].end == pytest.approx(len(spoken) * CHAR_SECONDS)


def test_matching_ignores_punctuation_quotes_and_spacing_differences():
    sentences = [
        'Bring "steel-toe" boots, if required.',
        "Shifts can start at 6:30 a.m. — arrive early!",
        "You'll earn $18.50/hr. (this can vary by site)",
    ]
    # TTS가 돌려준 정렬 문자열: 굽은 따옴표, 줄임표, 공백 차이, 다른 대시
    spoken = (
        "Bring “steel toe” boots if required.  "
        "Shifts can start at 6:30 a.m. -- arrive early! "
        "You’ll earn $18.50 / hr this can vary by site."
    )
    spans = sentence_spans(sentences, _alignment(spoken))

    assert spans[1].start == pytest.approx(_start_of(spoken, "Shifts"))
    assert spans[2].start == pytest.approx(_start_of(spoken, "You"))
    validate_monotonic(spans)


def test_accented_and_case_differences_still_match():
    sentences = ["Visit the café first.", "THEN find your trainer."]
    spoken = "Visit the café first. then find your trainer."
    spans = sentence_spans(sentences, _alignment(spoken))
    assert spans[1].start == pytest.approx(_start_of(spoken, "then"))


def test_unmatched_sentence_is_estimated_proportionally_and_stays_monotonic():
    sentences = ["Arrive early.", "You'll earn $18 an hour.", "Ask questions."]
    # TTS가 숫자를 말로 풀어 정렬 문자열이 대본과 다른 경우
    spoken = "Arrive early. You'll earn eighteen dollars an hour. Ask questions."
    spans = sentence_spans(sentences, _alignment(spoken))

    assert spans[2].start == pytest.approx(_start_of(spoken, "Ask"))
    assert spans[0].start < spans[1].start < spans[2].start
    validate_monotonic(spans)


def test_empty_sentence_list_returns_empty():
    assert sentence_spans([], _alignment("")) == []


def test_validate_monotonic_rejects_overlap_and_zero_length():
    with pytest.raises(ValueError):
        validate_monotonic([Span(0, 2), Span(1, 3)])
    with pytest.raises(ValueError):
        validate_monotonic([Span(0, 2), Span(2, 2)])
    validate_monotonic([Span(0, 2), Span(2, 3)])
