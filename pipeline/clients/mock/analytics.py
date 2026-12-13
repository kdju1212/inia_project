from __future__ import annotations

import random
from datetime import date


class MockAnalyticsClient:
    def video_metrics(self, video_ids: list[str], start: date, end: date) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for video_id in video_ids:
            rng = random.Random(video_id)
            views = rng.randint(50, 5000)
            result[video_id] = {
                "views": views,
                "estimated_minutes_watched": round(views * rng.uniform(2, 6), 1),
                "average_view_duration": round(rng.uniform(60, 400), 1),
                "average_view_percentage": round(rng.uniform(20, 70), 1),
                "subscribers_gained": rng.randint(0, 50),
                "likes": rng.randint(0, views // 10 + 1),
                "comments": rng.randint(0, views // 50 + 1),
                # 실제 API(reports.query)로는 받을 수 없는 지표라 실제 구현과 똑같이 None
                "impressions": None,
                "impressions_ctr": None,
            }
        return result

    def retention(self, video_id: str) -> list[dict]:
        rng = random.Random(f"{video_id}-retention")
        points = []
        watch_ratio = 1.0
        for pct in range(0, 101, 10):
            watch_ratio = max(0.0, watch_ratio - rng.uniform(0.02, 0.12))
            points.append({
                "elapsed_video_time_ratio": pct / 100,
                "audience_watch_ratio": round(watch_ratio, 3),
            })
        return points

    def traffic(self, video_id: str) -> list[dict]:
        rng = random.Random(f"{video_id}-traffic")
        sources = ["YT_SEARCH", "SUGGESTED_VIDEO", "BROWSE", "SHORTS", "EXTERNAL"]
        total_views = rng.randint(100, 3000)
        shares = [rng.random() for _ in sources]
        share_sum = sum(shares)
        return [
            {
                "traffic_source_type": source,
                "views": int(total_views * (share / share_sum)),
            }
            for source, share in zip(sources, shares)
        ]

    def search_terms(self, video_id: str) -> list[dict]:
        rng = random.Random(f"{video_id}-search")
        terms = ["first day at work", "what to expect first day", "first day tips", "new job orientation"]
        return [{"term": term, "views": rng.randint(1, 200)} for term in terms]
