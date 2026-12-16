"""구글 클라우드 Text-to-Speech 클라이언트.

ElevenLabs와 달리 글자별 시간 정보를 주지 않는다. 그래서 문장마다 따로 합성해 실제 오디오 길이를
재고, 문장 안의 글자 시간은 길이를 글자 수로 고르게 나눠 만든다. 문장 경계 시간은 정확하다.
"""

from __future__ import annotations

import base64
import logging
import tempfile
from pathlib import Path
from typing import Any

from pipeline.clients._retry import PermanentAPIError, api_retry, check_response
from pipeline.clients.tts import _SENTENCE_END, Alignment, concat_mp3, merge_alignments, split_text

logger = logging.getLogger(__name__)

GOOGLE_TTS_URL = "https://texttospeech.googleapis.com/v1/text:synthesize"
DEFAULT_VOICE = "en-US-Chirp3-HD-Charon"
DEFAULT_LANGUAGE = "en-US"
# 요청당 입력 한도는 5,000바이트. 영어 기준 여유를 두고 자른다.
MAX_CHARS_PER_REQUEST = 4_500


def voice_tier(voice: str) -> str:
    """비용 기록용 목소리 등급 (요금이 등급별로 다르다)."""
    lowered = voice.lower()
    for tier in ("chirp3-hd", "chirp-hd", "neural2", "wavenet", "studio", "polyglot", "news", "standard"):
        if tier in lowered:
            return tier
    return "other"


def split_sentences(text: str) -> list[str]:
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(text.strip()):
        if sentence.strip():
            pieces.extend(split_text(sentence.strip(), MAX_CHARS_PER_REQUEST))
    return pieces


def even_alignment(text: str, duration: float) -> tuple[list[str], list[float], list[float]]:
    chars = list(text)
    step = duration / max(len(chars), 1)
    return chars, [i * step for i in range(len(chars))], [(i + 1) * step for i in range(len(chars))]


class GoogleCloudTTSClient:
    """TTSClient 구현. synthesize의 voice_id/model은 ElevenLabs용이라 무시하고, 생성 때 받은 목소리를 쓴다."""

    cost_provider = "google_tts"

    def __init__(self, api_key: str, voice: str = DEFAULT_VOICE, language: str = DEFAULT_LANGUAGE,
                 session: Any = None):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._api_key = api_key
        self.voice = voice or DEFAULT_VOICE
        self.language = language or DEFAULT_LANGUAGE

    @property
    def cost_model(self) -> str:
        return voice_tier(self.voice)

    @api_retry
    def _post(self, text: str) -> bytes:
        response = self._session.post(
            GOOGLE_TTS_URL,
            headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
            json={
                "input": {"text": text},
                "voice": {"languageCode": self.language, "name": self.voice},
                "audioConfig": {"audioEncoding": "MP3", "sampleRateHertz": 44100},
            },
            timeout=120,
        )
        check_response(response, redact=(self._api_key,))
        audio = (response.json() or {}).get("audioContent")
        if not audio:
            raise PermanentAPIError("구글 TTS 응답에 audioContent가 없습니다.")
        return base64.b64decode(audio)

    def synthesize(self, text: str, out_mp3: Path, voice_id: str = "", model: str = "") -> Alignment:
        from pipeline.core.media import probe_duration

        pieces = split_sentences(text)
        if not pieces:
            raise PermanentAPIError("합성할 문장이 없습니다.")
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        parts: list[tuple[list[str], list[float], list[float]]] = []
        offsets: list[float] = []
        offset = 0.0
        with tempfile.TemporaryDirectory(dir=out_mp3.parent) as tmp:
            files: list[Path] = []
            for index, piece in enumerate(pieces):
                path = Path(tmp) / f"piece_{index:03d}.mp3"
                path.write_bytes(self._post(piece))
                duration = probe_duration(path)
                files.append(path)
                parts.append(even_alignment(piece, duration))
                offsets.append(offset)
                offset += duration
            concat_mp3(files, out_mp3)
        chars, starts, ends = merge_alignments(parts, offsets)
        return Alignment(chars=chars, starts=starts, ends=ends, duration=probe_duration(out_mp3))


def _selftest() -> str:
    from pipeline.clients.selftest import require_env
    from pipeline.core.settings import load_settings

    env = require_env("GOOGLE_TTS_API_KEY")
    tts_cfg = load_settings().config.get("tts") or {}
    client = GoogleCloudTTSClient(env["GOOGLE_TTS_API_KEY"], str(tts_cfg.get("google_voice") or DEFAULT_VOICE),
                                  str(tts_cfg.get("google_language") or DEFAULT_LANGUAGE))
    with tempfile.TemporaryDirectory() as tmp:
        alignment = client.synthesize("Welcome to your first day.", Path(tmp) / "selftest.mp3")
    return f"voice={client.voice} 한 문장 합성 {alignment.duration:.2f}s"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("tts", _selftest)
