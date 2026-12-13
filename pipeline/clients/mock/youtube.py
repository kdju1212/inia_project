from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path


class MockYouTubeClient:
    def upload_video(
        self,
        path: Path,
        title: str,
        description: str,
        tags: list[str],
        privacy: str,
        publish_at: datetime | None,
        made_for_kids: bool = False,
    ) -> str:
        video_id = f"mock_{uuid.uuid4().hex[:11]}"
        self._record(path, {
            "action": "upload_video",
            "video_id": video_id,
            "title": title,
            "description": description,
            "tags": tags,
            "privacy": privacy,
            "publish_at": publish_at.isoformat() if publish_at else None,
            "made_for_kids": made_for_kids,
            "source_path": str(path),
        })
        return video_id

    def set_thumbnail(self, video_id: str, path: Path) -> None:
        self._record(path, {
            "action": "set_thumbnail",
            "video_id": video_id,
            "thumbnail_path": str(path),
        })

    @staticmethod
    def _log_path(media_path: Path) -> Path:
        # <episode_dir>/renders|thumbs/<file> -> <episode_dir>/logs/upload_mock.json
        episode_dir = media_path.parent.parent
        return episode_dir / "logs" / "upload_mock.json"

    def _record(self, media_path: Path, entry: dict) -> None:
        log_path = self._log_path(media_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        records: list[dict] = []
        if log_path.exists():
            records = json.loads(log_path.read_text(encoding="utf-8"))

        entry["ts"] = datetime.now(timezone.utc).isoformat()
        records.append(entry)
        log_path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
