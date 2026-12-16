"""저가 이미지 생성: Replicate (기본 모델 black-forest-labs/flux-schnell).

`POST https://api.replicate.com/v1/models/{owner}/{name}/predictions` 에 `Prefer: wait` 헤더로
보내면 최대 60초 동안 결과를 기다려 준다. 그 안에 안 끝나면 `urls.get`을 폴링한다.
완료되면 `output`(이미지 URL 목록)의 첫 번째를 내려받아 저장한다.
캐릭터 기준 이미지(reference_images)는 이 모델에서 지원하지 않아 무시한다.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from pipeline.clients._retry import TransientAPIError, api_retry, check_response
from pipeline.clients.images import ImageGenerationError, ImageRequest, save_image_bytes

logger = logging.getLogger(__name__)

REPLICATE_API = "https://api.replicate.com/v1"
DEFAULT_MODEL = "black-forest-labs/flux-schnell"
POLL_SECONDS = 2.0
MAX_WAIT_SECONDS = 300.0
# 예측이 "failed"로 끝나면 한 번 더 시도한다 (가끔 같은 프롬프트도 다시 보내면 성공한다).
FAILED_PREDICTION_RETRIES = 1
_SUPPORTED_ASPECTS = {"16:9", "9:16", "1:1"}


class ReplicateImageClient:
    def __init__(self, api_token: str, model: str = DEFAULT_MODEL, session: Any = None):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._token = api_token
        self.model = model
        self._warned_refs = False
        self._sleep = time.sleep

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    @api_retry
    def _create(self, prompt: str, aspect: str, output_format: str) -> dict:
        response = self._session.post(
            f"{REPLICATE_API}/models/{self.model}/predictions",
            headers={**self._headers(), "Prefer": "wait=60"},
            json={"input": {
                "prompt": prompt,
                "aspect_ratio": aspect if aspect in _SUPPORTED_ASPECTS else "16:9",
                "num_outputs": 1,
                "output_format": output_format,
            }},
            timeout=90,
        )
        return check_response(response, redact=(self._token,)).json()

    @api_retry
    def _get(self, url: str) -> Any:
        response = self._session.get(url, headers=self._headers(), timeout=60)
        return check_response(response, redact=(self._token,))

    @api_retry
    def _download(self, url: str) -> bytes:
        """결과 이미지 URL은 서명이 들어 있는 저장소 주소라 인증 헤더를 붙이면 거절된다."""
        response = self._session.get(url, timeout=120)
        return check_response(response, redact=(self._token,)).content

    def _wait(self, prediction: dict) -> dict:
        waited = 0.0
        while prediction.get("status") in ("starting", "processing"):
            if waited >= MAX_WAIT_SECONDS:
                raise TransientAPIError(f"Replicate 예측이 {MAX_WAIT_SECONDS:.0f}초 안에 끝나지 않았습니다")
            self._sleep(POLL_SECONDS)
            waited += POLL_SECONDS
            prediction = self._get(prediction["urls"]["get"]).json()
        return prediction

    def generate(self, prompt: str, out_path: Path, model: str = "", aspect: str = "16:9",
                 reference_images: list[Path] | None = None) -> Path:
        if reference_images and not self._warned_refs:
            self._warned_refs = True
            logger.warning("Replicate %s 모델은 캐릭터 기준 이미지를 지원하지 않아 무시합니다.", self.model)
        fmt = "png" if out_path.suffix.lower() == ".png" else "jpg"
        for attempt in range(FAILED_PREDICTION_RETRIES + 1):
            prediction = self._wait(self._create(prompt, aspect, fmt))
            if prediction.get("status") == "succeeded":
                break
            detail = (f"{prediction.get('status')}: {str(prediction.get('error'))[:300]}"
                      f" | 로그: {str(prediction.get('logs') or '')[-300:]!r} | 프롬프트: {prompt[:200]!r}")
            if attempt < FAILED_PREDICTION_RETRIES:
                logger.warning("Replicate 이미지 생성 실패, 한 번 더 시도 (%s): %s", out_path.name, detail)
                continue
            raise ImageGenerationError(f"Replicate 이미지 생성 실패 ({out_path.name}) {detail}")
        output = prediction.get("output")
        url = output[0] if isinstance(output, list) and output else output
        if not isinstance(url, str) or not url:
            raise ImageGenerationError("Replicate 응답에 이미지 URL이 없습니다")
        return save_image_bytes(self._download(url), out_path)

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        return [self.generate(r.prompt, r.out_path, r.model, r.aspect, r.reference_images) for r in requests]


def _selftest() -> str:
    import tempfile

    from pipeline.clients.selftest import require_env

    env = require_env("REPLICATE_API_TOKEN")
    client = ReplicateImageClient(env["REPLICATE_API_TOKEN"])
    with tempfile.TemporaryDirectory() as tmp:
        out = client.generate("A simple flat illustration of a coffee mug on a desk.", Path(tmp) / "t.png")
        size = out.stat().st_size
    return f"model={client.model} 이미지 1장 생성 ({size} bytes)"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("images", _selftest)
