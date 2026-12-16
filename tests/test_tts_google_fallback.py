"""구글 클라우드 음성 + ElevenLabs 자동 전환 테스트 (실제 API 호출 없음)."""

from __future__ import annotations

import base64
import json
import subprocess
from datetime import date
from pathlib import Path

import pytest

from pipeline.clients.mock.tts import MockTTSClient
from pipeline.clients.tts import FallbackTTSClient, tts_cost_key
from pipeline.clients.tts_google import GoogleCloudTTSClient, split_sentences, voice_tier
from pipeline.core.costs import _compute_usd
from pipeline.core.settings import available_tts_providers, load_settings, tts_providers
from pipeline.flow import run_episode_stages
from pipeline.stages import s01_topic


def _silent_mp3(seconds: float) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", f"{seconds}",
         "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1"],
        capture_output=True, check=True,
    ).stdout


class _Resp:
    def __init__(self, status: int = 200, payload: dict | None = None, text: str = ""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text or json.dumps(self._payload)

    def json(self) -> dict:
        return self._payload


class _GoogleSession:
    def __init__(self, seconds: float = 1.0):
        self.calls: list[dict] = []
        self.audio = base64.b64encode(_silent_mp3(seconds)).decode()

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
        self.calls.append({"url": url, "headers": headers, "json": json})
        return _Resp(payload={"audioContent": self.audio})


# ---------- 구글 클라이언트 ----------


def test_google_synthesizes_each_sentence_and_keeps_exact_boundaries(tmp_path: Path):
    session = _GoogleSession(seconds=1.0)
    client = GoogleCloudTTSClient("g-key", voice="en-US-Chirp3-HD-Charon", session=session)
    text = "Bring your ID. Arrive early! Ask questions."
    alignment = client.synthesize(text, tmp_path / "c01.mp3", "eleven-voice", "eleven_model")

    assert [c["json"]["input"]["text"] for c in session.calls] == ["Bring your ID.", "Arrive early!", "Ask questions."]
    assert session.calls[0]["json"]["voice"] == {"languageCode": "en-US", "name": "en-US-Chirp3-HD-Charon"}
    assert session.calls[0]["headers"]["x-goog-api-key"] == "g-key"
    assert "g-key" not in session.calls[0]["url"]  # 키는 주소가 아니라 헤더로 보낸다
    assert "".join(alignment.chars) == text
    second = text.index("Arrive")
    assert alignment.starts[second] == pytest.approx(1.0, abs=0.1)  # 두 번째 문장은 첫 문장 길이만큼 뒤
    assert alignment.duration == pytest.approx(3.0, abs=0.2)
    assert (tmp_path / "c01.mp3").exists()


def test_google_error_hides_key(tmp_path: Path):
    from pipeline.clients._retry import HTTPStatusError

    class _Bad:
        def post(self, *args, **kwargs):
            return _Resp(403, text="API key g-secret not valid")

    client = GoogleCloudTTSClient("g-secret", session=_Bad())
    with pytest.raises(HTTPStatusError) as err:
        client._post.__wrapped__(client, "Hello.")  # 재시도 없이 한 번만
    assert "g-secret" not in str(err.value)


def test_split_sentences_and_voice_tier():
    assert split_sentences("One. Two?  Three!") == ["One.", "Two?", "Three!"]
    assert voice_tier("en-US-Chirp3-HD-Charon") == "chirp3-hd"
    assert voice_tier("en-US-Wavenet-D") == "wavenet"
    assert voice_tier("en-US-Standard-B") == "standard"


def test_google_cost_uses_voice_tier_pricing():
    pricing = {"google_tts": {"chirp3-hd": {"per_1m_chars_usd": 30}}}
    assert _compute_usd(pricing, "google_tts", "chirp3-hd", "chars", 10_000) == pytest.approx(0.3)


# ---------- 자동 전환 ----------


class _Failing:
    cost_provider = "google_tts"
    cost_model = "chirp3-hd"

    def __init__(self, fail_after: int = 0):
        self.calls = 0
        self.fail_after = fail_after

    def synthesize(self, text, out_mp3, voice_id, model):
        self.calls += 1
        if self.calls > self.fail_after:
            raise RuntimeError("quota exceeded")
        return MockTTSClient().synthesize(text, out_mp3, voice_id, model)


class _Eleven(MockTTSClient):
    cost_provider = "elevenlabs"
    cost_model = ""

    def __init__(self) -> None:
        self.calls = 0

    def synthesize(self, text, out_mp3, voice_id, model):  # type: ignore[override]
        self.calls += 1
        return super().synthesize(text, out_mp3, voice_id, model)


def test_fallback_switches_and_stays_on_second(tmp_path: Path):
    google, eleven = _Failing(fail_after=0), _Eleven()
    client = FallbackTTSClient([("google", google), ("elevenlabs", eleven)])
    client.synthesize("Hello there.", tmp_path / "a.mp3", "v", "m")
    client.synthesize("Hello again.", tmp_path / "b.mp3", "v", "m")
    assert client.active_name == "elevenlabs"
    assert google.calls == 1  # 한 번 실패한 뒤에는 다시 부르지 않는다
    assert eleven.calls == 2
    assert tts_cost_key(client, "eleven_multilingual_v2") == ("elevenlabs", "eleven_multilingual_v2")


def test_fallback_raises_when_all_fail(tmp_path: Path):
    client = FallbackTTSClient([("google", _Failing()), ("elevenlabs", _Failing())])
    with pytest.raises(RuntimeError):
        client.synthesize("Hello.", tmp_path / "a.mp3", "v", "m")


def test_s05_regenerates_whole_episode_when_voice_switches_midway(mock_settings):
    google, eleven = _Failing(fail_after=2), _Eleven()  # 챕터 2개까지 구글, 3번째에서 실패
    client = FallbackTTSClient([("google", google), ("elevenlabs", eleven)])
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=date(2026, 12, 16))
    episode = run_episode_stages(episode_dir, mock_settings, stop="s05_tts", clients={"tts": client})

    chapters = len(episode.chapters)
    assert episode.stages["s05_tts"].status == "done"
    # 첫 판: 구글 2챕터 + ElevenLabs 나머지 → 섞였으니 둘째 판에서 전체를 ElevenLabs로 다시 만든다
    assert eleven.calls == (chapters - 2) + chapters
    assert google.calls == 3  # 성공 2번 + 실패 1번, 그 뒤로는 부르지 않는다
    assert client.active_name == "elevenlabs"
    assert episode.tts_provider == "elevenlabs"  # 숏폼 훅도 이 목소리로 만든다


def test_pin_selects_the_service_used_for_the_main_video():
    client = FallbackTTSClient([("google", _Failing()), ("elevenlabs", _Eleven())])
    assert client.pin("elevenlabs") is True
    assert client.active_name == "elevenlabs"
    assert client.pin("unknown") is False


# ---------- 설정 ----------


def _write_config(root: Path, tts_block: str = "") -> None:
    (root / "config.yaml").write_text(f"budget:\n  daily_usd: 5\n{tts_block}", encoding="utf-8")
    (root / "rules.yaml").write_text("allow_public_upload: false\n", encoding="utf-8")


def test_tts_is_real_when_any_listed_provider_has_a_key(tmp_path: Path, monkeypatch):
    _write_config(tmp_path, "tts:\n  providers: [google, elevenlabs]\n")
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_TTS_API_KEY", raising=False)
    assert load_settings(tmp_path).is_mock("tts") is True

    monkeypatch.setenv("ELEVENLABS_API_KEY", "e")
    settings = load_settings(tmp_path)
    assert settings.is_mock("tts") is False
    assert available_tts_providers(settings.config) == ["elevenlabs"]

    monkeypatch.setenv("GOOGLE_TTS_API_KEY", "g")
    assert available_tts_providers(settings.config) == ["google", "elevenlabs"]


def test_factory_builds_fallback_only_when_two_keys(tmp_path: Path, monkeypatch):
    from pipeline.clients import get_client
    from pipeline.clients.tts import ElevenLabsTTSClient

    _write_config(tmp_path, "tts:\n  providers: [google, elevenlabs]\n")
    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.delenv("GOOGLE_TTS_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "e")
    assert isinstance(get_client("tts", load_settings(tmp_path)), ElevenLabsTTSClient)

    monkeypatch.setenv("GOOGLE_TTS_API_KEY", "g")
    client = get_client("tts", load_settings(tmp_path))
    assert isinstance(client, FallbackTTSClient)
    assert client.active_name == "google"


def test_tts_providers_defaults_and_rejects_unknown():
    assert tts_providers({}) == ["elevenlabs"]
    with pytest.raises(ValueError):
        tts_providers({"tts": {"providers": ["azure"]}})
