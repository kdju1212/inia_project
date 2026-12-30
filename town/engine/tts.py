"""내레이션 음성. 기본은 무료 Microsoft 음성(edge-tts), TOWN_MOCK=1이거나 edge-tts를 못 쓰면 목(무음).

외부 호출은 이 파일에서만 한다. 목은 글자 수로 길이를 어림해 무음 mp3를 만든다 (네트워크 없음, 비용 없음).
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

SECONDS_PER_CHAR = 0.12
MIN_SECONDS = 0.8


def is_mock() -> bool:
    return os.environ.get("TOWN_MOCK", "0") == "1"


def estimate_seconds(text: str) -> float:
    return max(MIN_SECONDS, len(text.replace(" ", "")) * SECONDS_PER_CHAR + 0.3)


def audio_seconds(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def _mock(text: str, out: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", f"{estimate_seconds(text):.2f}", "-q:a", "9", str(out)], check=True)


async def _edge(text: str, out: Path, voice: str, rate: str, pitch: str) -> None:
    import edge_tts

    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(out))


def synthesize(text: str, out: Path, voice: str, rate: str = "+0%", pitch: str = "+0Hz") -> float:
    """text를 읽은 mp3를 out에 쓰고 길이(초)를 돌려준다."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if is_mock():
        _mock(text, out)
    else:
        last: Exception | None = None
        for attempt in range(3):
            try:
                asyncio.run(_edge(text, out, voice, rate, pitch))
                break
            except Exception as exc:  # noqa: BLE001 - 네트워크 오류는 다시 시도
                last = exc
                logger.warning("edge-tts 실패 (%d/3): %s", attempt + 1, exc)
        else:
            raise RuntimeError(f"edge-tts 음성 만들기 실패: {last}")
    return audio_seconds(out)
