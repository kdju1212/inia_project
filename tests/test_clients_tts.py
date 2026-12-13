from pathlib import Path

import pytest

from pipeline.clients.mock.tts import MockTTSClient


def test_synthesize_creates_mp3_with_expected_duration(tmp_path: Path):
    client = MockTTSClient()
    text = "This is a short test sentence with ten words total here."  # 11 words
    out_mp3 = tmp_path / "chapter.mp3"

    alignment = client.synthesize(text, out_mp3, voice_id="mock-voice", model="mock-model")

    assert out_mp3.exists()
    expected_duration = len(text.split()) / 2.5
    assert alignment.duration == pytest.approx(expected_duration)


def test_synthesize_char_alignment_is_monotonic_and_covers_text(tmp_path: Path):
    client = MockTTSClient()
    text = "Arrive fifteen minutes early."
    out_mp3 = tmp_path / "chapter.mp3"

    alignment = client.synthesize(text, out_mp3, voice_id="mock-voice", model="mock-model")

    assert "".join(alignment.chars) == text
    assert len(alignment.chars) == len(alignment.starts) == len(alignment.ends)
    for start, end in zip(alignment.starts, alignment.ends):
        assert start < end
    for i in range(1, len(alignment.starts)):
        assert alignment.starts[i] >= alignment.starts[i - 1]
    assert alignment.ends[-1] == pytest.approx(alignment.duration)


def test_synthesize_short_text_uses_minimum_duration(tmp_path: Path):
    client = MockTTSClient()
    out_mp3 = tmp_path / "tiny.mp3"
    alignment = client.synthesize("Hi", out_mp3, voice_id="mock-voice", model="mock-model")
    assert alignment.duration >= 0.5
