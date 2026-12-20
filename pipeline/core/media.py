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


def concat_audio(sources: list[Path], out: Path) -> Path:
    """음성 파일들을 순서대로 이어 붙여 mp3 하나로 저장한다."""
    if not sources:
        raise ValueError("이어 붙일 음성 파일이 없습니다.")
    out.parent.mkdir(parents=True, exist_ok=True)
    inputs: list[str] = []
    for src in sources:
        inputs += ["-i", str(src)]
    streams = "".join(f"[{i}:a]" for i in range(len(sources)))
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex",
         f"{streams}concat=n={len(sources)}:v=0:a=1[out]", "-map", "[out]",
         "-c:a", "libmp3lame", "-q:a", "2", str(out)],
        check=True,
    )
    return out
