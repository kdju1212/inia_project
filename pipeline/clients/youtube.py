from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol


class YouTubeClient(Protocol):
    def upload_video(
        self,
        path: Path,
        title: str,
        description: str,
        tags: list[str],
        privacy: str,
        publish_at: datetime | None,
        made_for_kids: bool = False,
    ) -> str: ...

    def set_thumbnail(self, video_id: str, path: Path) -> None: ...
