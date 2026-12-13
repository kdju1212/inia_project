from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class ImageRequest:
    prompt: str
    out_path: Path
    model: str
    aspect: str = "16:9"
    reference_images: list[Path] = field(default_factory=list)


class ImageClient(Protocol):
    def generate(
        self,
        prompt: str,
        out_path: Path,
        model: str,
        aspect: str = "16:9",
        reference_images: list[Path] | None = None,
    ) -> Path: ...

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        """여러 장을 배치 API로 생성한다 (지원하지 않는 구현은 순차 생성)."""
        ...


# ---------------------------------------------------------------------------
# 실제 구현: Google Gemini (google-genai SDK)
# ---------------------------------------------------------------------------

import io  # noqa: E402
import logging  # noqa: E402
import time  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import PermanentAPIError, api_retry  # noqa: E402

logger = logging.getLogger(__name__)

_REF_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
BATCH_POLL_SECONDS = 30
BATCH_TIMEOUT_SECONDS = 3 * 60 * 60  # 배치는 최대 24시간까지 걸릴 수 있다. 3시간 넘으면 포기하고 동기로 생성
_BATCH_DONE_STATES = {"JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"}


class ImageGenerationError(PermanentAPIError):
    """응답에 이미지가 없을 때 (안전 필터 차단 등)."""


def save_image_bytes(data: bytes, out_path: Path) -> Path:
    """응답 이미지 바이트를 out_path 확장자 형식으로 저장한다 (JPEG로 와도 .png면 PNG로 변환)."""
    from PIL import Image

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(data)) as image:
        fmt = "PNG" if out_path.suffix.lower() == ".png" else "JPEG"
        (image.convert("RGB") if fmt == "JPEG" else image).save(out_path, format=fmt)
    return out_path


def first_inline_image(response: Any) -> bytes:
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                return inline.data
    reason = None
    feedback = getattr(response, "prompt_feedback", None)
    if feedback is not None:
        reason = getattr(feedback, "block_reason", None)
    candidates = getattr(response, "candidates", None) or []
    finish = getattr(candidates[0], "finish_reason", None) if candidates else None
    raise ImageGenerationError(f"응답에 이미지가 없습니다 (block_reason={reason}, finish_reason={finish}).")


class GeminiImageClient:
    """ImageClient의 실제 구현.

    - 레퍼런스 이미지(캐릭터 기준 이미지 등)를 프롬프트와 함께 contents로 보낸다.
    - image_config.aspect_ratio로 비율을 지정하고, response_modalities=["IMAGE"]로 이미지만 받는다.
    - generate_batch는 Gemini Developer API의 배치(inlined requests)로 보낸 뒤 폴링한다.
      시간 초과/실패한 항목은 동기 생성으로 채운다.
    """

    def __init__(self, api_key: str, sdk_client: Any = None,
                 poll_seconds: float = BATCH_POLL_SECONDS, batch_timeout: float = BATCH_TIMEOUT_SECONDS):
        if sdk_client is None:
            from google import genai

            sdk_client = genai.Client(api_key=api_key)
        self._client = sdk_client
        self.poll_seconds = poll_seconds
        self.batch_timeout = batch_timeout

    @staticmethod
    def _contents(prompt: str, reference_images: list[Path] | None) -> list[Any]:
        from google.genai import types

        contents: list[Any] = [prompt]
        for path in reference_images or []:
            mime = _REF_MIME.get(path.suffix.lower(), "image/png")
            contents.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime))
        return contents

    @staticmethod
    def _config(aspect: str) -> Any:
        from google.genai import types

        return types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=aspect),
        )

    @api_retry
    def _generate_content(self, model: str, contents: list[Any], aspect: str) -> Any:
        return self._client.models.generate_content(model=model, contents=contents, config=self._config(aspect))

    def generate(
        self,
        prompt: str,
        out_path: Path,
        model: str,
        aspect: str = "16:9",
        reference_images: list[Path] | None = None,
    ) -> Path:
        response = self._generate_content(model, self._contents(prompt, reference_images), aspect)
        return save_image_bytes(first_inline_image(response), out_path)

    @api_retry
    def _create_batch(self, model: str, inlined: list[Any]) -> Any:
        return self._client.batches.create(model=model, src=inlined, config={"display_name": "first-day-guide-images"})

    @api_retry
    def _get_batch(self, name: str) -> Any:
        return self._client.batches.get(name=name)

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        if not requests:
            return []
        from google.genai import types

        done: dict[int, Path] = {}
        # 배치 작업은 모델 하나 단위라 모델별로 묶는다
        by_model: dict[str, list[int]] = {}
        for index, request in enumerate(requests):
            by_model.setdefault(request.model, []).append(index)

        for model, indices in by_model.items():
            inlined = [
                types.InlinedRequest(
                    contents=self._contents(requests[i].prompt, requests[i].reference_images),
                    config=self._config(requests[i].aspect),
                    metadata={"index": str(i)},
                )
                for i in indices
            ]
            try:
                job = self._create_batch(model, inlined)
                job = self._wait(job)
            except Exception as exc:  # noqa: BLE001 - 배치 실패 시 아래 동기 생성으로 대체
                logger.warning("이미지 배치 실패(%s), 동기 생성으로 대체: %s", model, exc)
                continue
            responses = getattr(getattr(job, "dest", None), "inlined_responses", None) or []
            for position, item in enumerate(responses):
                metadata = getattr(item, "metadata", None) or {}
                index = int(metadata.get("index", indices[position] if position < len(indices) else -1))
                if index not in indices or getattr(item, "error", None) is not None or item.response is None:
                    continue
                try:
                    done[index] = save_image_bytes(first_inline_image(item.response), requests[index].out_path)
                except ImageGenerationError as exc:
                    logger.warning("배치 결과 %d번에 이미지 없음: %s", index, exc)

        for index, request in enumerate(requests):
            if index not in done:
                done[index] = self.generate(request.prompt, request.out_path, request.model,
                                            request.aspect, request.reference_images)
        return [done[index] for index in range(len(requests))]

    def _wait(self, job: Any) -> Any:
        deadline = time.monotonic() + self.batch_timeout
        while True:
            state = getattr(getattr(job, "state", None), "value", None) or str(getattr(job, "state", ""))
            if state in _BATCH_DONE_STATES:
                if state != "JOB_STATE_SUCCEEDED":
                    raise ImageGenerationError(f"배치 작업 종료 상태: {state} ({getattr(job, 'error', None)})")
                return job
            if time.monotonic() > deadline:
                try:
                    self._client.batches.cancel(name=job.name)
                except Exception:  # noqa: BLE001
                    logger.warning("배치 취소 실패: %s", job.name)
                raise ImageGenerationError(f"배치 작업 시간 초과({self.batch_timeout:.0f}s): {job.name}")
            time.sleep(self.poll_seconds)
            job = self._get_batch(job.name)


def _selftest() -> str:
    import tempfile

    from pipeline.clients.selftest import require_env
    from pipeline.core.settings import load_settings

    env = require_env("GEMINI_API_KEY")
    model = load_settings().config["models"]["image_scene"]
    client = GeminiImageClient(env["GEMINI_API_KEY"])
    with tempfile.TemporaryDirectory() as tmp:
        out = client.generate("A simple flat illustration of a coffee mug on a desk.", Path(tmp) / "selftest.png", model)
        size = out.stat().st_size
    return f"model={model} 이미지 1장 생성 ({size} bytes)"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("images", _selftest)


def image_cost_key(config: dict, gemini_model: str) -> tuple[str, str]:
    """비용 기록용 (provider, model). images.provider에 따라 실제로 호출하는 서비스와 모델을 돌려준다."""
    images_cfg = config.get("images") or {}
    provider = str(images_cfg.get("provider") or "gemini")
    if provider == "replicate":
        return "replicate", str(images_cfg.get("replicate_model") or "black-forest-labs/flux-schnell")
    if provider == "cloudflare":
        return "cloudflare", str(images_cfg.get("cloudflare_model") or "@cf/black-forest-labs/flux-1-schnell")
    return "gemini", gemini_model
