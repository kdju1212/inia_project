"""무료 이미지 생성: Cloudflare Workers AI (FLUX.1 schnell).

`POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}`
본문 `{"prompt": ..., "steps": 4}` → 응답 `{"result": {"image": "<base64>"}, "success": true}`.
정사각형으로 나오므로 요청한 비율(16:9, 9:16)에 맞게 가운데를 잘라 저장한다.
캐릭터 기준 이미지(reference_images)는 지원하지 않아 무시한다.
"""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any

from pipeline.clients._retry import api_retry, check_response
from pipeline.clients.images import ImageGenerationError, ImageRequest

logger = logging.getLogger(__name__)

CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"
DEFAULT_MODEL = "@cf/black-forest-labs/flux-1-schnell"
MAX_PROMPT_CHARS = 2048
_ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1)}


def crop_to_aspect(data: bytes, out_path: Path, aspect: str) -> Path:
    """이미지를 aspect 비율로 가운데를 잘라 out_path 확장자 형식으로 저장한다."""
    from PIL import Image

    ratio_w, ratio_h = _ASPECTS.get(aspect, (16, 9))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(data)) as image:
        image = image.convert("RGB")
        width, height = image.size
        target = ratio_w / ratio_h
        if width / height > target:
            new_w = int(height * target)
            left = (width - new_w) // 2
            image = image.crop((left, 0, left + new_w, height))
        else:
            new_h = int(width / target)
            top = (height - new_h) // 2
            image = image.crop((0, top, width, top + new_h))
        image.save(out_path, format="PNG" if out_path.suffix.lower() == ".png" else "JPEG")
    return out_path


class CloudflareImageClient:
    def __init__(self, account_id: str, api_token: str, model: str = DEFAULT_MODEL, steps: int = 4,
                 session: Any = None):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._token = api_token
        self._url = f"{CLOUDFLARE_API}/accounts/{account_id}/ai/run/{model}"
        self.model = model
        self.steps = steps
        self._warned_refs = False

    @api_retry
    def _post(self, prompt: str) -> dict:
        response = self._session.post(
            self._url,
            headers={"Authorization": f"Bearer {self._token}"},
            json={"prompt": prompt[:MAX_PROMPT_CHARS], "steps": self.steps},
            timeout=120,
        )
        return check_response(response, redact=(self._token,)).json()

    def generate(self, prompt: str, out_path: Path, model: str = "", aspect: str = "16:9",
                 reference_images: list[Path] | None = None) -> Path:
        if reference_images and not self._warned_refs:
            self._warned_refs = True
            logger.warning("Cloudflare 이미지 생성은 캐릭터 기준 이미지를 지원하지 않아 무시합니다.")
        data = self._post(prompt)
        image_b64 = (data.get("result") or {}).get("image")
        if not data.get("success", True) or not image_b64:
            raise ImageGenerationError(f"Cloudflare 응답에 이미지가 없습니다: {str(data.get('errors'))[:300]}")
        return crop_to_aspect(base64.b64decode(image_b64), out_path, aspect)

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        """배치 API가 없어 한 장씩 만든다 (무료 한도에서 분당 호출이 몰리지 않게)."""
        return [self.generate(r.prompt, r.out_path, r.model, r.aspect, r.reference_images) for r in requests]


def _selftest() -> str:
    import tempfile

    from pipeline.clients.selftest import require_env

    env = require_env("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN")
    client = CloudflareImageClient(env["CLOUDFLARE_ACCOUNT_ID"], env["CLOUDFLARE_API_TOKEN"])
    with tempfile.TemporaryDirectory() as tmp:
        out = client.generate("A simple flat illustration of a coffee mug on a desk.", Path(tmp) / "t.png")
        size = out.stat().st_size
    return f"model={client.model} 이미지 1장 생성 ({size} bytes)"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("images", _selftest)
