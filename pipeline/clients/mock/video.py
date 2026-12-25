"""목 영상 클라이언트: 첫 장면 이미지를 천천히 확대하는 무음 mp4를 ffmpeg로 만든다 (비용 없음)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from pipeline.clients.video_replicate import VideoResult

FPS = 30


class MockVideoClient:
    model = "mock-video"

    def properties(self) -> dict:
        return {"prompt": {}, "first_frame_image": {}, "duration": {}, "resolution": {}}

    def generate(self, prompt: str, image: Path, out_path: Path, duration: int = 6,
                 resolution: str = "768P") -> VideoResult:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frames = int(duration * FPS)
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(image),
            "-vf", (f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    f"zoompan=z='min(zoom+0.0015,1.2)':d={frames}:s=1080x1920:fps={FPS}"),
            "-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264", str(out_path),
        ]
        subprocess.run(cmd, check=True)
        return VideoResult(out_path, float(duration), resolution, "mock")
