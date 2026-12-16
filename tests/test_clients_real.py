"""실제 클라이언트 구현을 가짜 SDK/세션으로 검증한다. 네트워크 호출과 과금은 일어나지 않는다."""

from __future__ import annotations

import base64
import io
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from pipeline.clients._retry import HTTPStatusError, PermanentAPIError, api_retry, is_retryable
from pipeline.clients.llm import (
    WEB_SEARCH_TOOL_TYPE,
    AnthropicLLMClient,
    LLMResponseError,
    extract_json,
)
from pipeline.schemas.llm_outputs import ImageQCOutput

# ---------------------------------------------------------------------------
# 재시도 정책
# ---------------------------------------------------------------------------


def _status_error(code: int) -> Exception:
    exc = Exception(f"status {code}")
    exc.status_code = code  # type: ignore[attr-defined]
    return exc


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_status_error(401), False),
        (_status_error(403), False),
        (_status_error(400), False),
        (_status_error(429), True),
        (_status_error(503), True),
        (ConnectionError("reset"), True),
        (PermanentAPIError("no"), False),
        (ValueError("bad json"), False),
    ],
)
def test_is_retryable(exc, expected):
    assert is_retryable(exc) is expected


def _no_sleep(func):
    func.retry.sleep = lambda _seconds: None
    return func


def test_api_retry_does_not_retry_auth_errors():
    calls = []

    @api_retry
    def call():
        calls.append(1)
        raise _status_error(401)

    _no_sleep(call)
    with pytest.raises(Exception, match="401"):
        call()
    assert len(calls) == 1


def test_api_retry_retries_server_errors_up_to_three_times():
    calls = []

    @api_retry
    def call():
        calls.append(1)
        raise _status_error(503)

    _no_sleep(call)
    with pytest.raises(Exception, match="503"):
        call()
    assert len(calls) == 3


# ---------------------------------------------------------------------------
# LLM (Anthropic)
# ---------------------------------------------------------------------------


def test_extract_json_handles_fences_and_chatter():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": [1, 2]} thanks') == {"a": [1, 2]}
    assert extract_json("[1, 2]") == [1, 2]
    with pytest.raises(ValueError):
        extract_json("no json here")


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def _message(content, stop_reason="end_turn", searches=0, model="claude-sonnet-5-5",
             input_tokens=100, output_tokens=50, cache_read=0, cache_write=0):
    usage = SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_write,
        server_tool_use=SimpleNamespace(web_search_requests=searches),
    )
    return SimpleNamespace(content=content, stop_reason=stop_reason, usage=usage, model=model, stop_details=None)


class FakeAnthropic:
    """client.beta.messages.stream(...)만 흉내 낸다. 보낸 파라미터를 기록하고 준비된 응답을 차례로 돌려준다."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **params):
        self.calls.append(json.loads(json.dumps(params, default=lambda o: getattr(o, "__dict__", str(o)))))
        message = self.responses.pop(0)

        class _Ctx:
            def __enter__(self_inner):
                return SimpleNamespace(get_final_message=lambda: message)

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()


def test_llm_web_search_tool_cache_and_usage():
    search_result = SimpleNamespace(type="web_search_tool_result")
    fake = FakeAnthropic([
        _message([_text("Let me search."), SimpleNamespace(type="server_tool_use"), search_result],
                 stop_reason="pause_turn", searches=3, cache_write=900),
        _message([search_result, _text('{"pass": true, '), _text('"reason": "ok"}')], searches=2, cache_read=900),
    ])
    client = AnthropicLLMClient("unused", default_model="claude-sonnet-5-5", sdk_client=fake)
    data = client.complete_json("image_qc", {"image_prompt": "x"}, ImageQCOutput,
                                web_search=True, max_searches=5)
    assert data == {"pass": True, "reason": "ok"}

    first = fake.calls[0]
    assert first["tools"] == [{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": 5}]
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["fallbacks"] == "default"
    # pause_turn이면 지금까지의 응답을 assistant 턴으로 붙여 이어 간다
    assert fake.calls[1]["messages"][-1]["role"] == "assistant"

    usage = client.last_usage
    assert (usage.input_tokens, usage.output_tokens, usage.searches) == (200, 100, 5)
    assert (usage.cache_write_tokens, usage.cache_read_tokens) == (900, 900)


def test_llm_without_search_sends_no_tools_and_attaches_images(tmp_path):
    image = tmp_path / "scene.png"
    Image.new("RGB", (4, 4)).save(image)
    fake = FakeAnthropic([_message([_text('{"pass": false, "reason": "logo"}')])])
    client = AnthropicLLMClient("unused", default_model="m", sdk_client=fake)
    client.complete_json("image_qc", {"image_prompt": "x"}, ImageQCOutput, images=[image])
    call = fake.calls[0]
    assert "tools" not in call
    blocks = call["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/png"
    assert blocks[-1]["type"] == "text"


def test_llm_repairs_invalid_json_once():
    fake = FakeAnthropic([
        _message([_text('{"reason": "missing pass"}')]),
        _message([_text('{"pass": true, "reason": "fixed"}')]),
    ])
    client = AnthropicLLMClient("unused", default_model="m", sdk_client=fake)
    data = client.complete_json("image_qc", {"image_prompt": "x"}, ImageQCOutput)
    assert data["reason"] == "fixed"
    assert fake.calls[1]["messages"][-1]["role"] == "user"
    assert client.last_usage.input_tokens == 200  # 두 번 호출한 토큰 모두 기록


def test_llm_refusal_and_truncation_raise():
    for stop_reason in ("refusal", "max_tokens"):
        fake = FakeAnthropic([_message([_text("")], stop_reason=stop_reason)])
        client = AnthropicLLMClient("unused", default_model="m", sdk_client=fake)
        with pytest.raises(LLMResponseError):
            client.complete_json("image_qc", {"image_prompt": "x"}, ImageQCOutput)


def test_cost_recorder_records_cache_tokens(tmp_path):
    from pipeline.clients.llm import LLMUsage
    from pipeline.core.costs import CostRecorder
    from pipeline.core.db import init_db

    pricing = tmp_path / "pricing.yaml"
    pricing.write_text(
        "anthropic:\n  m:\n    input_per_mtok_usd: 10\n    output_per_mtok_usd: 20\n"
        "  web_search:\n    per_search_usd: 0.01\n",
        encoding="utf-8",
    )
    conn = init_db(tmp_path / "app.db")
    recorder = CostRecorder(conn, pricing, "ep", "s02_research")
    usd = recorder.record_llm(LLMUsage(model="m", input_tokens=1_000_000, output_tokens=0,
                                       searches=2, cache_write_tokens=1_000_000, cache_read_tokens=1_000_000))
    # 10 + 12.5(쓰기 1.25배) + 1(읽기 0.1배) + 0.02
    assert usd == pytest.approx(23.52)


# ---------------------------------------------------------------------------
# TTS (ElevenLabs)
# ---------------------------------------------------------------------------


def _silent_mp3(seconds: float) -> bytes:
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", f"{seconds}",
         "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "pipe:1"],
        capture_output=True, check=True,
    )
    return result.stdout


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload or {})

    def json(self):
        return self._payload


class FakeTTSSession:
    def __init__(self, seconds_per_chunk=1.0):
        self.bodies: list[dict] = []
        self.seconds = seconds_per_chunk
        self.audio = base64.b64encode(_silent_mp3(seconds_per_chunk)).decode()

    def post(self, url, params=None, headers=None, json=None, timeout=None):
        self.bodies.append(json)
        n = len(json["text"])
        step = self.seconds / n
        return FakeResponse(payload={
            "audio_base64": self.audio,
            "alignment": {
                "characters": list(json["text"]),
                "character_start_times_seconds": [i * step for i in range(n)],
                "character_end_times_seconds": [(i + 1) * step for i in range(n)],
            },
        })


def test_tts_single_request(tmp_path):
    from pipeline.clients.tts import ElevenLabsTTSClient

    session = FakeTTSSession()
    client = ElevenLabsTTSClient("key", session=session)
    alignment = client.synthesize("Hello there.", tmp_path / "a.mp3", "voice", "eleven_multilingual_v2")
    assert alignment.chars == list("Hello there.")
    assert alignment.duration == pytest.approx(1.0, abs=0.1)
    assert session.bodies[0]["model_id"] == "eleven_multilingual_v2"


def test_tts_splits_long_text_and_offsets_alignment(tmp_path, monkeypatch):
    from pipeline.clients import tts as tts_module

    monkeypatch.setitem(tts_module.MODEL_CHAR_LIMITS, "tiny", 30)
    session = FakeTTSSession(seconds_per_chunk=1.0)
    client = tts_module.ElevenLabsTTSClient("key", session=session)
    text = "First sentence here. Second sentence here. Third one now."
    alignment = client.synthesize(text, tmp_path / "long.mp3", "voice", "tiny")

    assert len(session.bodies) == 3
    assert all(len(body["text"]) <= 30 for body in session.bodies)
    assert "previous_text" in session.bodies[1] and "next_text" in session.bodies[1]
    # 조각 사이 공백을 넣어 원문 글자 순서와 같아진다
    assert "".join(alignment.chars) == text
    assert alignment.starts == sorted(alignment.starts)
    assert alignment.starts[-1] > 2.0  # 세 번째 조각은 앞 두 조각 길이만큼 밀린다
    assert alignment.duration == pytest.approx(3.0, abs=0.2)


def test_tts_error_does_not_leak_key():
    from pipeline.clients.tts import ElevenLabsTTSClient

    class Session:
        def post(self, *args, **kwargs):
            return FakeResponse(status_code=401, text="invalid key secret-key-123")

    client = ElevenLabsTTSClient("secret-key-123", session=Session())
    with pytest.raises(HTTPStatusError) as info:
        client._post.__wrapped__(client, "voice", {"text": "x"})  # 재시도 없이 한 번만
    assert "secret-key-123" not in str(info.value)
    assert info.value.status_code == 401


# ---------------------------------------------------------------------------
# 텔레그램, 인스타그램
# ---------------------------------------------------------------------------


def test_telegram_splits_and_redacts_token():
    from pipeline.clients.telegram import TelegramBotClient

    sent: list[dict] = []

    class Session:
        def post(self, url, json=None, timeout=None):
            sent.append(json)
            return FakeResponse(payload={"ok": True, "result": {}})

    client = TelegramBotClient("123:SECRET", "42", session=Session())
    client.send("line\n" * 2000)
    assert len(sent) == 3 and all(len(m["text"]) <= 4096 for m in sent)
    assert "".join(m["text"] for m in sent) == "line\n" * 2000

    class FailSession:
        def post(self, url, json=None, timeout=None):
            return FakeResponse(status_code=401, text=f"Unauthorized for {url}")

    client = TelegramBotClient("123:SECRET", "42", session=FailSession())
    with pytest.raises(HTTPStatusError) as info:
        client._call.__wrapped__(client, "sendMessage", {})
    assert "SECRET" not in str(info.value)


class FakeGraphSession:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.posts: list[tuple[str, dict, dict]] = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append((url, data, headers))
        return FakeResponse(payload={"id": "container-1" if url.endswith("/media") else "media-9"})

    def get(self, url, params=None, headers=None, timeout=None):
        return FakeResponse(payload={"status_code": self.statuses.pop(0), "status": "detail"})


def test_instagram_publish_reel_polls_until_finished():
    from pipeline.clients.instagram import InstagramGraphClient

    session = FakeGraphSession(["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
    client = InstagramGraphClient("ig-user", "TOKEN", session=session, base_url="https://graph.example/v1", poll_seconds=0)
    assert client.publish_reel("https://cdn.example/x.mp4", "caption") == "media-9"
    create_url, create_data, headers = session.posts[0]
    assert create_url == "https://graph.example/v1/ig-user/media"
    assert create_data["media_type"] == "REELS" and create_data["video_url"] == "https://cdn.example/x.mp4"
    assert headers["Authorization"] == "Bearer TOKEN"
    assert "TOKEN" not in create_url
    assert session.posts[1][1] == {"creation_id": "container-1"}


def test_instagram_container_error_fails():
    from pipeline.clients.instagram import InstagramGraphClient

    session = FakeGraphSession(["ERROR"])
    client = InstagramGraphClient("u", "t", session=session, base_url="https://g", poll_seconds=0)
    with pytest.raises(PermanentAPIError):
        client.publish_reel("https://cdn.example/x.mp4", "c")


# ---------------------------------------------------------------------------
# 유튜브 / 분석
# ---------------------------------------------------------------------------


def test_youtube_video_body_schedules_as_private():
    from pipeline.clients.youtube import video_body

    publish_at = datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)
    body = video_body("T" * 150, "desc", ["tag"] * 300, "public", publish_at, False)
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == "2026-12-14T23:00:00Z"
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert len(body["snippet"]["title"]) == 100
    assert sum(len(t) + 1 for t in body["snippet"]["tags"]) <= 480

    body = video_body("T", "d", [], "private", None, False)
    assert "publishAt" not in body["status"]


def test_youtube_upload_uses_resumable_insert(tmp_path):
    from pipeline.clients.youtube import YouTubeDataClient

    video = tmp_path / "v.mp4"
    video.write_bytes(b"\x00" * 10)
    inserted: dict = {}

    class Request:
        def __init__(self):
            self.n = 0

        def next_chunk(self):
            self.n += 1
            if self.n == 1:
                return SimpleNamespace(progress=lambda: 0.5), None
            return None, {"id": "vid123", "status": {"privacyStatus": "private"}}

    class Videos:
        def insert(self, **kwargs):
            inserted.update(kwargs)
            return Request()

    service = SimpleNamespace(videos=lambda: Videos())
    client = YouTubeDataClient(service=service)
    assert client.upload_video(video, "t", "d", [], "private", None) == "vid123"
    assert inserted["media_body"].resumable() is True
    assert inserted["part"] == "snippet,status"


def test_analytics_maps_columns_and_marks_impressions_unavailable():
    from datetime import date

    from pipeline.clients.analytics import YouTubeAnalyticsClient

    captured: dict = {}

    class Reports:
        def query(self, **params):
            captured.update(params)
            response = {
                "columnHeaders": [{"name": "video"}, {"name": "views"}, {"name": "estimatedMinutesWatched"},
                                  {"name": "averageViewDuration"}, {"name": "averageViewPercentage"},
                                  {"name": "subscribersGained"}, {"name": "likes"}, {"name": "comments"}],
                "rows": [["v1", 120, 300.5, 150, 42.0, 3, 10, 2]],
            }
            return SimpleNamespace(execute=lambda: response)

    client = YouTubeAnalyticsClient(service=SimpleNamespace(reports=lambda: Reports()))
    result = client.video_metrics(["v1", "v2"], date(2026, 12, 1), date(2026, 12, 7))
    assert captured["ids"] == "channel==MINE" and captured["filters"] == "video==v1,v2"
    assert result["v1"]["views"] == 120 and result["v1"]["estimated_minutes_watched"] == 300.5
    assert result["v1"]["impressions"] is None and result["v1"]["impressions_ctr"] is None
    assert result["v2"]["views"] is None


# ---------------------------------------------------------------------------
# 저장소 / 이미지
# ---------------------------------------------------------------------------


def test_storage_upload_and_cleanup(tmp_path):
    from pipeline.clients.storage import S3StorageClient

    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    deleted: list[str] = []
    uploaded: list[tuple] = []

    class S3:
        def upload_file(self, path, bucket, key, ExtraArgs=None):
            uploaded.append((bucket, key, ExtraArgs))

        def list_objects_v2(self, **params):
            return {"Contents": [
                {"Key": "reels/old.mp4", "LastModified": now - timedelta(days=8)},
                {"Key": "reels/new.mp4", "LastModified": now - timedelta(days=1)},
            ], "IsTruncated": False}

        def delete_objects(self, Bucket, Delete):
            deleted.extend(obj["Key"] for obj in Delete["Objects"])

    client = S3StorageClient("https://r2.example", "bucket", "a", "s", "https://pub.example/", s3=S3())
    video = tmp_path / "short_1.mp4"
    video.write_bytes(b"x")
    url = client.upload_public(video)
    assert url.startswith("https://pub.example/reels/") and url.endswith("-short_1.mp4")
    assert uploaded[0][2] == {"ContentType": "video/mp4"}
    assert client.cleanup(now=now) == 1
    assert deleted == ["reels/old.mp4"]


def _png_bytes(color=(10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, format="JPEG")  # JPEG로 와도 PNG로 저장되는지 확인
    return buffer.getvalue()


def _image_response(data: bytes | None):
    parts = [SimpleNamespace(inline_data=SimpleNamespace(data=data) if data else None, text=None)]
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts), finish_reason="STOP")],
                           prompt_feedback=None)


def test_gemini_generate_with_reference_and_aspect(tmp_path):
    from pipeline.clients.images import GeminiImageClient

    ref = tmp_path / "ref.png"
    Image.new("RGB", (4, 4)).save(ref)
    calls: list[dict] = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        return _image_response(_png_bytes())

    fake = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    client = GeminiImageClient("k", sdk_client=fake)
    out = client.generate("a scene", tmp_path / "out" / "img.png", "img-model", "9:16", [ref])
    with Image.open(out) as saved:
        assert saved.format == "PNG"
    assert calls[0]["model"] == "img-model"
    assert calls[0]["config"].image_config.aspect_ratio == "9:16"
    assert calls[0]["config"].response_modalities == ["IMAGE"]
    assert len(calls[0]["contents"]) == 2  # 프롬프트 + 레퍼런스 이미지


def test_gemini_batch_falls_back_to_sync_for_missing_results(tmp_path):
    from pipeline.clients.images import GeminiImageClient, ImageRequest

    sync_calls: list[str] = []

    def generate_content(**kwargs):
        sync_calls.append(kwargs["contents"][0])
        return _image_response(_png_bytes())

    def create(model, src, config=None):
        responses = [
            SimpleNamespace(metadata={"index": "0"}, response=_image_response(_png_bytes()), error=None),
            SimpleNamespace(metadata={"index": "1"}, response=_image_response(None), error=None),  # 이미지 없음
        ]
        return SimpleNamespace(name="batches/1", state=SimpleNamespace(value="JOB_STATE_SUCCEEDED"),
                               dest=SimpleNamespace(inlined_responses=responses))

    fake = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content),
                           batches=SimpleNamespace(create=create, get=None))
    client = GeminiImageClient("k", sdk_client=fake, poll_seconds=0)
    requests = [ImageRequest(f"scene {i}", tmp_path / f"{i}.png", "m") for i in range(3)]
    paths = client.generate_batch(requests)
    assert [p.name for p in paths] == ["0.png", "1.png", "2.png"]
    assert all(p.exists() for p in paths)
    assert sync_calls == ["scene 1", "scene 2"]  # 배치에서 못 받은 것만 동기로 생성


def test_elevenlabs_picks_premade_voice_when_voice_id_empty():
    from pipeline.clients.tts import ElevenLabsTTSClient

    class _R:
        status_code = 200
        text = ""

        def json(self):
            return {"voices": [
                {"voice_id": "cloned1", "name": "Mine", "category": "cloned"},
                {"voice_id": "pre1", "name": "Narrator", "category": "premade"},
            ]}

    class _S:
        gets = 0

        def get(self, url, headers=None, timeout=None):
            self.gets += 1
            assert url.endswith("/v1/voices") and headers["xi-api-key"] == "k"
            return _R()

    session = _S()
    client = ElevenLabsTTSClient("k", session=session)
    assert client.default_voice_id() == "pre1"
    assert client.default_voice_id() == "pre1"
    assert session.gets == 1  # 한 번만 조회하고 재사용


def test_cloudflare_image_client_crops_to_aspect(tmp_path):
    import base64 as _b64
    import io as _io

    from PIL import Image as _Image

    from pipeline.clients.images_cloudflare import CloudflareImageClient

    buf = _io.BytesIO()
    _Image.new("RGB", (1024, 1024), (200, 10, 10)).save(buf, format="JPEG")
    body = {"result": {"image": _b64.b64encode(buf.getvalue()).decode()}, "success": True}

    class _R:
        status_code = 200
        text = ""

        def json(self):
            return body

    calls = []

    class _S:
        def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
            calls.append((url, headers, json))
            return _R()

    client = CloudflareImageClient("acct", "tok", session=_S())
    out = client.generate("x" * 3000, tmp_path / "a.png", "ignored", "16:9", [tmp_path / "ref.png"])
    with _Image.open(out) as img:
        assert img.size == (1024, 576)
    out2 = client.generate("p", tmp_path / "b.png", "", "9:16")
    with _Image.open(out2) as img:
        assert img.size == (576, 1024)
    url, headers, payload = calls[0]
    assert url.endswith("/accounts/acct/ai/run/@cf/black-forest-labs/flux-1-schnell")
    assert headers["Authorization"] == "Bearer tok"
    assert len(payload["prompt"]) == 2048 and payload["steps"] == 4


def test_cloudflare_missing_image_raises(tmp_path):
    from pipeline.clients.images import ImageGenerationError
    from pipeline.clients.images_cloudflare import CloudflareImageClient

    class _R:
        status_code = 200
        text = ""

        def json(self):
            return {"success": False, "errors": [{"message": "blocked"}], "result": {}}

    class _S:
        def post(self, *a, **k):
            return _R()

    with pytest.raises(ImageGenerationError):
        CloudflareImageClient("a", "t", session=_S()).generate("p", tmp_path / "x.png")


class _ReplicateResp:
    def __init__(self, body=None, content=b"", status=200):
        self.status_code = status
        self._body = body or {}
        self.content = content
        self.text = ""

    def json(self):
        return self._body


def _png_bytes() -> bytes:
    import io as _io

    from PIL import Image as _Image

    buf = _io.BytesIO()
    _Image.new("RGB", (32, 18), (1, 2, 3)).save(buf, format="PNG")
    return buf.getvalue()


def test_replicate_generates_with_wait_and_polling(tmp_path):
    from pipeline.clients.images_replicate import ReplicateImageClient

    class _S:
        def __init__(self):
            self.posts, self.gets = [], []

        def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
            self.posts.append((url, headers, json))
            return _ReplicateResp({"status": "processing", "urls": {"get": "https://api.test/p/1"}})

        def get(self, url, headers=None, timeout=None):
            self.gets.append(url)
            if url.startswith("https://delivery.test"):
                assert headers is None, "결과 이미지 다운로드에는 인증 헤더를 붙이지 않는다"
            if url == "https://api.test/p/1":
                return _ReplicateResp({"status": "succeeded", "output": ["https://delivery.test/out.png"]})
            return _ReplicateResp(content=_png_bytes())

    session = _S()
    client = ReplicateImageClient("r8_secret", session=session)
    client._sleep = lambda _s: None
    out = client.generate("a desk", tmp_path / "img.png", "ignored", "9:16", [tmp_path / "ref.png"])
    assert out.exists()
    url, headers, payload = session.posts[0]
    assert url.endswith("/models/black-forest-labs/flux-schnell/predictions")
    assert headers["Authorization"] == "Bearer r8_secret" and headers["Prefer"].startswith("wait")
    assert payload["input"]["aspect_ratio"] == "9:16" and payload["input"]["output_format"] == "png"
    assert session.gets == ["https://api.test/p/1", "https://delivery.test/out.png"]


def test_replicate_failed_prediction_raises(tmp_path):
    from pipeline.clients.images import ImageGenerationError
    from pipeline.clients.images_replicate import ReplicateImageClient

    class _S:
        def post(self, *a, **k):
            return _ReplicateResp({"status": "failed", "error": "NSFW content detected"})

    with pytest.raises(ImageGenerationError, match="NSFW content detected"):
        ReplicateImageClient("t", session=_S()).generate("p", tmp_path / "x.jpg")


def test_replicate_retries_a_failed_prediction_once(tmp_path):
    from pipeline.clients.images_replicate import ReplicateImageClient

    class _S:
        def __init__(self):
            self.posts = 0

        def post(self, *a, **k):
            self.posts += 1
            if self.posts == 1:
                return _ReplicateResp({"status": "failed", "error": "User Input Error"})
            return _ReplicateResp({"status": "succeeded", "output": ["https://delivery.test/out.png"]})

        def get(self, url, headers=None, timeout=None):
            return _ReplicateResp(content=_png_bytes())

    session = _S()
    assert ReplicateImageClient("t", session=session).generate("p", tmp_path / "x.png").exists()
    assert session.posts == 2


def test_image_cost_key_and_pricing():
    from pipeline.clients.images import image_cost_key
    from pipeline.core.costs import _compute_usd

    assert image_cost_key({"images": {"provider": "replicate"}}, "g") == ("replicate", "black-forest-labs/flux-schnell")
    assert image_cost_key({"images": {"provider": "gemini"}}, "g") == ("gemini", "g")
    pricing = {"replicate": {"black-forest-labs/flux-schnell": {"per_image_usd": 0.003}}}
    assert _compute_usd(pricing, "replicate", "black-forest-labs/flux-schnell", "images", 10) == pytest.approx(0.03)
