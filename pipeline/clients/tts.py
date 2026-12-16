from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class Alignment:
    chars: list[str]
    starts: list[float]
    ends: list[float]
    duration: float


class TTSClient(Protocol):
    def synthesize(self, text: str, out_mp3: Path, voice_id: str, model: str) -> Alignment: ...


# ---------------------------------------------------------------------------
# 실제 구현: ElevenLabs text-to-speech with-timestamps (HTTP API)
# ---------------------------------------------------------------------------

import base64  # noqa: E402
import logging  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import PermanentAPIError, api_retry, check_response  # noqa: E402

logger = logging.getLogger(__name__)

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
OUTPUT_FORMAT = "mp3_44100_128"
# 모델별 요청당 최대 문자 수. 모르는 모델은 가장 보수적인 값으로 자른다.
MODEL_CHAR_LIMITS = {
    "eleven_multilingual_v2": 10_000,
    "eleven_turbo_v2_5": 40_000,
    "eleven_flash_v2_5": 40_000,
    "eleven_v3": 5_000,
}
DEFAULT_CHAR_LIMIT = 5_000
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def split_text(text: str, limit: int) -> list[str]:
    """문장 경계에서 limit 이하 조각으로 나눈다. 한 문장이 limit보다 길면 공백에서 자른다."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= limit:
            current = candidate
        else:
            chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks


def merge_alignments(parts: list[tuple[list[str], list[float], list[float]]], offsets: list[float]) -> tuple[list[str], list[float], list[float]]:
    """조각별 정렬을 이어 붙인다. 각 조각 시간에 앞 조각들의 실제 오디오 길이(offset)를 더하고,
    조각 사이에는 공백 한 글자를 넣어 원문 글자 순서와 맞춘다."""
    chars: list[str] = []
    starts: list[float] = []
    ends: list[float] = []
    for index, ((c, s, e), offset) in enumerate(zip(parts, offsets)):
        if index > 0:
            chars.append(" ")
            starts.append(offset)
            ends.append(offset)
        chars.extend(c)
        starts.extend(t + offset for t in s)
        ends.extend(t + offset for t in e)
    return chars, starts, ends


def concat_mp3(parts: list[Path], out_mp3: Path) -> None:
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as listing:
        for part in parts:
            listing.write(f"file '{part.resolve()}'\n")
        list_path = Path(listing.name)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_path),
             "-c:a", "libmp3lame", "-b:a", "128k", str(out_mp3)],
            check=True,
        )
    finally:
        list_path.unlink(missing_ok=True)


class ElevenLabsTTSClient:
    """TTSClient의 실제 구현. /v1/text-to-speech/{voice_id}/with-timestamps 로
    audio_base64 + 글자 단위 alignment를 받는다. 문자 제한을 넘으면 문장 경계에서 나눠
    호출하고, 앞 조각들의 실제 길이만큼 시간을 밀어 이어 붙인다."""

    cost_provider = "elevenlabs"
    cost_model = ""  # 빈 값이면 s05가 config의 tts_model을 쓴다

    def __init__(self, api_key: str, session: Any = None, base_url: str = ELEVENLABS_BASE_URL):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._default_voice: str | None = None

    @api_retry
    def _get_voices(self) -> dict:
        response = self._session.get(
            f"{self.base_url}/v1/voices",
            headers={"xi-api-key": self._api_key},
            timeout=60,
        )
        check_response(response, redact=(self._api_key,))
        return response.json()

    def default_voice_id(self) -> str:
        """config에 목소리 ID가 없을 때 쓸 목소리. 계정에서 쓸 수 있는 기본(premade) 목소리 중 첫 번째."""
        if self._default_voice:
            return self._default_voice
        voices = self._get_voices().get("voices") or []
        premade = [v for v in voices if v.get("category") == "premade"] or voices
        if not premade:
            raise PermanentAPIError("models.tts_voice_id가 비어 있고, 계정에서 쓸 수 있는 목소리도 없습니다.")
        chosen = premade[0]
        self._default_voice = str(chosen["voice_id"])
        logger.warning(
            "models.tts_voice_id가 비어 있어 기본 목소리 '%s'(%s)를 씁니다. 원하는 목소리 ID를 config.yaml에 넣으세요.",
            chosen.get("name", "?"), self._default_voice,
        )
        return self._default_voice

    @api_retry
    def _post(self, voice_id: str, body: dict) -> dict:
        response = self._session.post(
            f"{self.base_url}/v1/text-to-speech/{voice_id}/with-timestamps",
            params={"output_format": OUTPUT_FORMAT},
            headers={"xi-api-key": self._api_key, "Content-Type": "application/json"},
            json=body,
            timeout=300,
        )
        check_response(response, redact=(self._api_key,))
        return response.json()

    def _synthesize_chunk(self, text: str, voice_id: str, model: str,
                          previous_text: str | None, next_text: str | None) -> tuple[bytes, list[str], list[float], list[float]]:
        body: dict[str, Any] = {"text": text, "model_id": model}
        if previous_text:
            body["previous_text"] = previous_text[-1000:]
        if next_text:
            body["next_text"] = next_text[:1000]
        data = self._post(voice_id, body)
        alignment = data.get("alignment") or {}
        chars = alignment.get("characters") or []
        starts = alignment.get("character_start_times_seconds") or []
        ends = alignment.get("character_end_times_seconds") or []
        if not data.get("audio_base64") or not (len(chars) == len(starts) == len(ends)):
            raise PermanentAPIError("ElevenLabs 응답에 audio_base64 또는 alignment가 없습니다.")
        return base64.b64decode(data["audio_base64"]), chars, starts, ends

    def synthesize(self, text: str, out_mp3: Path, voice_id: str, model: str) -> Alignment:
        from pipeline.core.media import probe_duration

        if not voice_id:
            voice_id = self.default_voice_id()
        limit = MODEL_CHAR_LIMITS.get(model, DEFAULT_CHAR_LIMIT)
        chunks = split_text(text, limit)
        out_mp3.parent.mkdir(parents=True, exist_ok=True)

        if len(chunks) == 1:
            audio, chars, starts, ends = self._synthesize_chunk(text, voice_id, model, None, None)
            out_mp3.write_bytes(audio)
            return Alignment(chars=chars, starts=starts, ends=ends, duration=probe_duration(out_mp3))

        parts: list[tuple[list[str], list[float], list[float]]] = []
        offsets: list[float] = []
        offset = 0.0
        with tempfile.TemporaryDirectory(dir=out_mp3.parent) as tmp:
            chunk_files: list[Path] = []
            for index, chunk in enumerate(chunks):
                previous_text = chunks[index - 1] if index > 0 else None
                next_text = chunks[index + 1] if index + 1 < len(chunks) else None
                audio, chars, starts, ends = self._synthesize_chunk(chunk, voice_id, model, previous_text, next_text)
                chunk_path = Path(tmp) / f"chunk_{index:03d}.mp3"
                chunk_path.write_bytes(audio)
                chunk_files.append(chunk_path)
                parts.append((chars, starts, ends))
                offsets.append(offset)
                offset += probe_duration(chunk_path)  # 실제 오디오 길이로 다음 조각 시작점 보정
            concat_mp3(chunk_files, out_mp3)
        chars, starts, ends = merge_alignments(parts, offsets)
        logger.info("TTS %d조각으로 나눠 합성 (%d자)", len(chunks), len(text))
        return Alignment(chars=chars, starts=starts, ends=ends, duration=probe_duration(out_mp3))


def tts_cost_key(client: Any, default_model: str) -> tuple[str, str]:
    """비용 기록에 쓸 (provider, model). 클라이언트가 알려 주지 않으면 ElevenLabs로 본다."""
    provider = str(getattr(client, "cost_provider", "") or "elevenlabs")
    model = str(getattr(client, "cost_model", "") or default_model)
    return provider, model


class FallbackTTSClient:
    """여러 음성 서비스를 순서대로 쓴다. 지금 쓰는 서비스가 실패하면 다음 서비스로 넘어가고,
    한 번 넘어가면 되돌아가지 않는다 (같은 영상 안에서 목소리가 바뀌지 않게, s05가 전체를 다시 만든다)."""

    def __init__(self, clients: list[tuple[str, Any]]):
        if not clients:
            raise ValueError("음성 서비스가 하나도 없습니다.")
        self._clients = clients
        self._index = 0

    @property
    def active_name(self) -> str:
        return self._clients[self._index][0]

    @property
    def cost_provider(self) -> str:
        return str(getattr(self._clients[self._index][1], "cost_provider", "") or "elevenlabs")

    @property
    def cost_model(self) -> str:
        return str(getattr(self._clients[self._index][1], "cost_model", "") or "")

    def pin(self, cost_provider: str) -> bool:
        """본편과 같은 목소리를 쓰도록 해당 서비스로 고정한다 (그 뒤 순위로는 계속 넘어갈 수 있다)."""
        for index, (_, client) in enumerate(self._clients):
            if getattr(client, "cost_provider", "") == cost_provider:
                self._index = index
                return True
        return False

    def synthesize(self, text: str, out_mp3: Path, voice_id: str, model: str) -> Alignment:
        while True:
            name, client = self._clients[self._index]
            try:
                return client.synthesize(text, out_mp3, voice_id, model)
            except Exception as exc:  # noqa: BLE001 - 어떤 실패든 다음 서비스로 넘긴다
                if self._index + 1 >= len(self._clients):
                    raise
                self._index += 1
                logger.warning("음성 서비스 '%s' 실패(%s) → '%s'로 넘어감", name,
                               str(exc)[:200], self.active_name)


def _selftest() -> str:
    from pipeline.clients.selftest import require_env
    from pipeline.core.settings import load_settings

    env = require_env("ELEVENLABS_API_KEY")
    models = load_settings().config["models"]
    voice_id = models.get("tts_voice_id") or ""
    if not voice_id:
        raise PermanentAPIError("config.yaml의 models.tts_voice_id를 먼저 채우세요 (ElevenLabs Voice Library에서 복사).")
    client = ElevenLabsTTSClient(env["ELEVENLABS_API_KEY"])
    with tempfile.TemporaryDirectory() as tmp:
        alignment = client.synthesize("Welcome to your first day.", Path(tmp) / "selftest.mp3", voice_id, models["tts_model"])
    return f"model={models['tts_model']} 한 문장 합성 {alignment.duration:.2f}s, 글자 {len(alignment.chars)}개"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("tts", _selftest)
