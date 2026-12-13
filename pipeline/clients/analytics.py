from __future__ import annotations

from datetime import date
from typing import Protocol


class AnalyticsClient(Protocol):
    def video_metrics(self, video_ids: list[str], start: date, end: date) -> dict[str, dict]: ...

    def retention(self, video_id: str) -> list[dict]: ...

    def traffic(self, video_id: str) -> list[dict]: ...
