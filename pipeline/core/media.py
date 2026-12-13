from __future__ import annotations

import subprocess
from pathlib import Path


def probe_duration(path: Path) -> float:
    """ffprobe로 미디어 파일 길이(초)를 읽는다."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def trim_audio(src: Path, start: float, end: float, out: Path) -> Path:
    """src의 [start, end) 구간을 잘라 mp3로 저장한다."""
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
         "-c:a", "libmp3lame", "-q:a", "4", str(out)],
        check=True,
    )
    return out
