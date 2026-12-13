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
