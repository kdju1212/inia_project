"""영상 클라이언트(Replicate)와 목 영상 클라이언트. 실제 호출 없이 가짜 세션으로만 시험한다."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image

from pipeline.clients.video_replicate import ReplicateVideoClient, VideoGenerationError
from pipeline.core.costs import _compute_usd

SCHEMA = {"latest_version": {"openapi_schema": {"components": {"schemas": {"Input": {"properties": {
    "prompt": {}, "first_frame_image": {}, "duration": {}, "resolution": {}, "prompt_optimizer": {},
}}}}}}}


class _Resp:
    def __init__(self, status: int = 200, data: object = None, content: bytes = b""):
        self.status_code = status
        self._data = data
        self.content = content
        self.text = ""
        self.headers: dict = {}

    def json(self) -> object:
        return self._data

    def raise_for_status(self) -> None:
        pass


class _Session:
    def __init__(self, final_status: str = "succeeded"):
        self.posted: list[dict] = []
        self.final_status = final_status

    def get(self, url: str, headers: dict | None = None, timeout: int = 0) -> _Resp:
        if url.endswith("/models/minimax/h3-lite"):
            return _Resp(data=SCHEMA)
        if url.endswith("/predictions/p1"):
            return _Resp(data={"id": "p1", "status": self.final_status, "output": "https://files/out.mp4",
                               "error": "bad"})
        assert headers is None, "결과 파일을 받을 때는 인증 헤더를 붙이지 않는다"
        return _Resp(content=b"MP4DATA")

    def post(self, url: str, headers: dict, json: dict, timeout: int) -> _Resp:
        self.posted.append(json)
        return _Resp(data={"id": "p1", "status": "starting", "urls": {"get": "https://api/predictions/p1"}})


def _image(tmp_path: Path) -> Path:
    path = tmp_path / "scene.png"
    Image.new("RGB", (9, 16), "white").save(path)
    return path


def test_generate_sends_only_supported_inputs_and_downloads(tmp_path: Path) -> None:
    session = _Session()
    client = ReplicateVideoClient("tok", session=session)
    client._sleep = lambda _s: None
    result = client.generate("wave", _image(tmp_path), tmp_path / "c.mp4", duration=6, resolution="768P")
    sent = session.posted[0]["input"]
    assert sent["first_frame_image"].startswith("data:image/png;base64,")
    assert sent["duration"] == 6 and sent["resolution"] == "768P" and sent["prompt_optimizer"] is False
    assert result.path.read_bytes() == b"MP4DATA"
    assert result.seconds == 6.0


def test_failed_prediction_raises(tmp_path: Path) -> None:
    client = ReplicateVideoClient("tok", session=_Session(final_status="failed"))
    client._sleep = lambda _s: None
    with pytest.raises(VideoGenerationError):
        client.generate("wave", _image(tmp_path), tmp_path / "c.mp4")


def test_video_seconds_pricing_uses_resolution_rate() -> None:
    pricing = {"replicate": {"minimax/h3-lite": {"per_second_usd_768p": 0.04, "per_second_usd_480p": 0.025}}}
    assert _compute_usd(pricing, "replicate", "minimax/h3-lite", "video_seconds_768p", 6) == pytest.approx(0.24)
    assert _compute_usd(pricing, "replicate", "minimax/h3-lite", "video_seconds_480p", 4) == pytest.approx(0.1)


def test_repo_pricing_has_h3_lite() -> None:
    import yaml

    pricing = yaml.safe_load((Path(__file__).resolve().parent.parent / "data" / "pricing.yaml").read_text())
    assert pricing["replicate"]["minimax/h3-lite"]["per_second_usd_768p"] > 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")
def test_mock_video_client_makes_vertical_clip(tmp_path: Path) -> None:
    from pipeline.clients.mock.video import MockVideoClient

    result = MockVideoClient().generate("x", _image(tmp_path), tmp_path / "m.mp4", duration=1)
    assert result.path.stat().st_size > 0


def test_kontext_image_model_sends_reference_as_input_image(tmp_path: Path) -> None:
    from pipeline.clients.images_replicate import ReplicateImageClient

    class _ImgSession:
        def __init__(self) -> None:
            self.posted: list[dict] = []

        def post(self, url: str, headers: dict, json: dict, timeout: int) -> _Resp:
            self.posted.append(json)
            return _Resp(data={"status": "succeeded", "output": "https://files/img.png"})

        def get(self, url: str, timeout: int = 0, headers: dict | None = None) -> _Resp:
            buf = tmp_path / "png.png"
            Image.new("RGB", (4, 4), "red").save(buf)
            return _Resp(content=buf.read_bytes())

    ref = _image(tmp_path)
    kontext = _ImgSession()
    ReplicateImageClient("tok", model="black-forest-labs/flux-kontext-pro", session=kontext).generate(
        "scene", tmp_path / "a.png", aspect="9:16", reference_images=[ref])
    sent = kontext.posted[0]["input"]
    assert sent["input_image"].startswith("data:image/png;base64,") and "num_outputs" not in sent

    schnell = _ImgSession()
    ReplicateImageClient("tok", session=schnell).generate("scene", tmp_path / "b.png", aspect="9:16",
                                                          reference_images=[ref])
    sent = schnell.posted[0]["input"]
    assert "input_image" not in sent and sent["num_outputs"] == 1


def test_rate_limit_waits_for_retry_after() -> None:
    from pipeline.clients._retry import HTTPStatusError, call_with_rate_limit

    calls, sleeps = [], []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise HTTPStatusError(429, '{"detail":"throttled","status":429,"retry_after":10}')
        return "ok"

    assert call_with_rate_limit(flaky, sleeps.append) == "ok"
    assert sleeps == [11, 11]


def test_rate_limit_does_not_retry_other_errors() -> None:
    from pipeline.clients._retry import HTTPStatusError, call_with_rate_limit

    def bad() -> str:
        raise HTTPStatusError(401, "unauthorized")

    with pytest.raises(HTTPStatusError):
        call_with_rate_limit(bad, lambda _s: None)
