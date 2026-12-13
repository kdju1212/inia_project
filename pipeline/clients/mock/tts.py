from __future__ import annotations

import subprocess
from pathlib import Path

from pipeline.clients.tts import Alignment

WORDS_PER_SECOND = 2.5
MIN_DURATION_SECONDS = 0.5


class MockTTSClient:
    def synthesize(self, text: str, out_mp3: Path, voice_id: str, model: str) -> Alignment:
        word_count = max(len(text.split()), 1)
        duration = max(word_count / WORDS_PER_SECOND, MIN_DURATION_SECONDS)

        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                "-t", f"{duration:.3f}",
                "-q:a", "9",
                str(out_mp3),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        chars = list(text)
        n = len(chars)
        if n == 0:
            return Alignment(chars=[], starts=[], ends=[], duration=duration)

        step = duration / n
        starts = [i * step for i in range(n)]
        ends = [(i + 1) * step for i in range(n)]
        return Alignment(chars=chars, starts=starts, ends=ends, duration=duration)
