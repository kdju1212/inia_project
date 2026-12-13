"""주간 개선/롤백이 공통으로 쓰는 에피소드별 성과 집계."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pipeline.core.episode_io import load_episode
from pipeline.core.settings import Settings
from pipeline.core.topics import read_topics, topics_path

MIN_SAMPLES = 3  # 에피소드 3개 미만인 값은 판단하지 않는다


@dataclass
class EpisodeScore:
    episode_id: str
    created: date
    config_version: str
    category: str | None
    title_pattern: str
    length_minutes: float | None
    hook_seconds: float | None
    target_minutes: float | None
    long_views_per_day: float | None = None
    long_avg_view_percentage: float | None = None
    shorts: list[tuple[str, float]] = field(default_factory=list)  # (유형, 하루 평균 조회수)


def classify_title(title: str | None) -> str:
    """config title.patterns_weight의 패턴 이름으로 제목을 분류한다."""
    text = (title or "").strip().lower()
    if text.endswith("?"):
        return "question"
    if re.match(r"^how\b", text) or "how to" in text:
        return "how_to"
    if "mistake" in text:
        return "mistakes"
    return "first_day"


def length_bucket(minutes: float | None) -> str:
    if minutes is None:
        return "unknown"
    if minutes < 10:
        return "<10min"
    if minutes < 13:
        return "10-13min"
    return "13min+"


def _latest_judgeable(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT m.video_id, m.views, m.average_view_percentage, m.date, m.publish_date FROM metrics_daily m "
        "WHERE m.judgeable = 1 AND m.date = (SELECT MAX(date) FROM metrics_daily WHERE video_id = m.video_id "
        "AND judgeable = 1)"
    ).fetchall()
    result: dict[str, dict] = {}
    for video_id, views, avp, collected, published in rows:
        days = max(1, (date.fromisoformat(collected) - date.fromisoformat(published)).days) if published else 1
        result[video_id] = {
            "views_per_day": (views / days) if views is not None else None,
            "average_view_percentage": avp,
        }
    return result


def _snapshots(conn: sqlite3.Connection) -> dict[str, dict]:
    return {version: json.loads(body) for version, body in conn.execute("SELECT version, config_json FROM config_snapshots")}


def episode_scores(settings: Settings, conn: sqlite3.Connection, since: date, until: date) -> list[EpisodeScore]:
    """created_at이 [since, until] 안인 에피소드의 성과. 판단 가능한(3일 지난) 지표만 쓴다."""
    path = topics_path(settings)
    categories = {row.slug: row.category for row in read_topics(path)} if path.exists() else {}
    metrics = _latest_judgeable(conn)
    snapshots = _snapshots(conn)
    scores: list[EpisodeScore] = []
    for episode_json in sorted((settings.repo_root / "episodes").glob("*/episode.json")):
        episode = load_episode(episode_json.parent)
        created = episode.created_at.date()
        if not (since <= created <= until) or "long" not in episode.uploads:
            continue
        ends = [s.end for c in episode.chapters for s in c.sentences if s.end is not None]
        script_cfg = (snapshots.get(episode.config_version) or {}).get("script") or {}
        score = EpisodeScore(
            episode_id=episode.id,
            created=created,
            config_version=episode.config_version,
            category=categories.get(episode.topic_slug),
            title_pattern=classify_title(episode.title),
            length_minutes=round(max(ends) / 60, 1) if ends else None,
            hook_seconds=script_cfg.get("hook_seconds"),
            target_minutes=script_cfg.get("target_minutes"),
        )
        long_metrics = metrics.get(episode.uploads["long"].get("video_id", ""))
        if long_metrics:
            score.long_views_per_day = long_metrics["views_per_day"]
            score.long_avg_view_percentage = long_metrics["average_view_percentage"]
        for short in episode.shorts:
            record = episode.uploads.get(short.id) or {}
            short_metrics = metrics.get(record.get("video_id", ""))
            if short_metrics and short_metrics["views_per_day"] is not None:
                score.shorts.append((short.type, short_metrics["views_per_day"]))
        scores.append(score)
    return scores


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def group_summary(pairs: list[tuple[object, float, float | None]]) -> dict[str, dict]:
    """(그룹 값, 하루 조회수, 평균 시청 비율) 목록을 그룹별로 묶는다. 3개 미만 그룹은 판단 제외로 표시."""
    groups: dict[str, list[tuple[float, float | None]]] = {}
    for value, views, avp in pairs:
        groups.setdefault(str(value), []).append((views, avp))
    summary: dict[str, dict] = {}
    for value, items in sorted(groups.items()):
        if len(items) < MIN_SAMPLES:
            summary[value] = {"n": len(items), "excluded": f"에피소드 {MIN_SAMPLES}개 미만 — 판단 제외"}
            continue
        avps = [a for _, a in items if a is not None]
        summary[value] = {
            "n": len(items),
            "avg_views_per_day": round(mean([v for v, _ in items]) or 0, 2),
            "avg_view_percentage": round(mean(avps), 1) if avps else None,
        }
    return summary


def build_metrics_summary(scores: list[EpisodeScore], since: date, until: date) -> dict:
    judged = [s for s in scores if s.long_views_per_day is not None]

    def pairs(attr: str, transform=lambda v: v) -> list[tuple[object, float, float | None]]:
        return [(transform(getattr(s, attr)), s.long_views_per_day, s.long_avg_view_percentage) for s in judged]  # type: ignore[misc]

    short_pairs = [(kind, views, None) for s in scores for kind, views in s.shorts]
    return {
        "period": {"from": since.isoformat(), "to": until.isoformat()},
        "episodes": len(scores),
        "judgeable_episodes": len(judged),
        "metric_note": "long 지표는 롱폼 하루 평균 조회수와 평균 시청 비율(%). 노출수/CTR은 API 미제공.",
        "by_category": group_summary(pairs("category")),
        "by_title_pattern": group_summary(pairs("title_pattern")),
        "by_length": group_summary(pairs("length_minutes", length_bucket)),
        "by_hook_seconds": group_summary(pairs("hook_seconds")),
        "by_target_minutes": group_summary(pairs("target_minutes")),
        "by_config_version": group_summary(pairs("config_version")),
        "by_short_type": group_summary(short_pairs),
    }
