"""이미지 → 짧은 영상 클립: Replicate 영상 모델 (기본 minimax/h3-lite).

첫 장면 이미지(`first_frame_image`)와 움직임 설명(`prompt`)을 보내면 몇 초짜리 mp4를 만든다.
영상은 1분 넘게 걸리므로 `Prefer: wait` 없이 만들고 `urls.get`을 폴링한다.
입력 이름이 모델마다 달라서, 보내기 전에 모델의 입력 형식(OpenAPI 스키마)을 읽어 없는 입력은 빼고 보낸다.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pipeline.clients._retry import TransientAPIError, api_retry, call_with_rate_limit, check_response

logger = logging.getLogger(__name__)

REPLICATE_API = "https://api.replicate.com/v1"
DEFAULT_MODEL = "minimax/h3-lite"
POLL_SECONDS = 5.0
MAX_WAIT_SECONDS = 900.0


class VideoGenerationError(RuntimeError):
    pass


@dataclass
class VideoResult:
    path: Path
    seconds: float  # 비용 계산용: 모델이 만든 영상 길이(요청한 길이)
    resolution: str
    prediction_id: str = ""


def image_data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def input_properties(model_info: dict) -> dict[str, Any]:
    """GET /models/{owner}/{name} 응답에서 입력 항목(이름 → 스키마)을 꺼낸다."""
    schema = ((model_info.get("latest_version") or {}).get("openapi_schema") or {})
    return (((schema.get("components") or {}).get("schemas") or {}).get("Input") or {}).get("properties") or {}


class ReplicateVideoClient:
    def __init__(self, api_token: str, model: str = DEFAULT_MODEL, session: Any = None):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._token = api_token
        self.model = model
        self._sleep = time.sleep
        self._properties: dict[str, Any] | None = None

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    @api_retry
    def model_info(self) -> dict:
        response = self._session.get(f"{REPLICATE_API}/models/{self.model}", headers=self._headers(), timeout=60)
        return check_response(response, redact=(self._token,)).json()

    def properties(self) -> dict[str, Any]:
        if self._properties is None:
            self._properties = input_properties(self.model_info())
        return self._properties

    @api_retry
    def _create(self, payload: dict) -> dict:
        response = self._session.post(
            f"{REPLICATE_API}/models/{self.model}/predictions",
            headers=self._headers(), json={"input": payload}, timeout=120,
        )
        return check_response(response, redact=(self._token,)).json()

    @api_retry
    def _get(self, url: str) -> dict:
        response = self._session.get(url, headers=self._headers(), timeout=60)
        return check_response(response, redact=(self._token,)).json()

    @api_retry
    def _download(self, url: str) -> bytes:
        """결과 URL은 서명이 들어 있는 저장소 주소라 인증 헤더를 붙이지 않는다."""
        response = self._session.get(url, timeout=300)
        return check_response(response, redact=(self._token,)).content

    def _wait(self, prediction: dict) -> dict:
        waited = 0.0
        while prediction.get("status") in ("starting", "processing"):
            if waited >= MAX_WAIT_SECONDS:
                raise TransientAPIError(f"Replicate 영상 예측이 {MAX_WAIT_SECONDS:.0f}초 안에 끝나지 않았습니다")
            self._sleep(POLL_SECONDS)
            waited += POLL_SECONDS
            prediction = self._get(prediction["urls"]["get"])
        return prediction

    def build_input(self, prompt: str, image: Path, duration: int, resolution: str) -> dict:
        """모델이 받는 입력만 골라 담는다. 이미지 입력 이름은 first_frame_image → image 순으로 찾는다."""
        props = self.properties()
        payload: dict[str, Any] = {"prompt": prompt}
        image_key = next((k for k in ("first_frame_image", "image", "start_image") if k in props), None)
        if image_key is None:
            raise VideoGenerationError(f"{self.model} 모델에 첫 장면 이미지 입력이 없습니다: {sorted(props)}")
        payload[image_key] = image_data_uri(image)
        if "duration" in props:
            payload["duration"] = duration
        if "resolution" in props:
            payload["resolution"] = resolution
        if "prompt_optimizer" in props:
            payload["prompt_optimizer"] = False  # 프롬프트를 모델이 멋대로 늘리지 않게
        return payload

    def generate(self, prompt: str, image: Path, out_path: Path, duration: int = 6,
                 resolution: str = "768P") -> VideoResult:
        payload = self.build_input(prompt, image, duration, resolution)
        prediction = self._wait(call_with_rate_limit(lambda: self._create(payload), self._sleep))
        if prediction.get("status") != "succeeded":
            raise VideoGenerationError(
                f"Replicate 영상 생성 실패 ({out_path.name}) {prediction.get('status')}: "
                f"{str(prediction.get('error'))[:300]}"
            )
        output = prediction.get("output")
        url = output[0] if isinstance(output, list) and output else output
        if not isinstance(url, str) or not url:
            raise VideoGenerationError("Replicate 응답에 영상 URL이 없습니다")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(self._download(url))
        return VideoResult(out_path, float(payload.get("duration", duration)), resolution, str(prediction.get("id", "")))
