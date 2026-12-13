from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from pipeline.core.settings import Settings

TOPIC_FIELDS = ("slug", "job_title", "company", "category", "priority", "status")


@dataclass
class TopicRow:
    slug: str
    job_title: str
    company: str
    category: str
    priority: int
    status: str


def topics_path(settings: Settings) -> Path:
    return settings.repo_root / "data" / "topics.csv"


def read_topics(path: Path) -> list[TopicRow]:
    with path.open(encoding="utf-8", newline="") as f:
        return [
            TopicRow(
                slug=row["slug"],
                job_title=row["job_title"],
                company=row["company"],
                category=row["category"],
                priority=int(row["priority"] or 0),
                status=row["status"],
            )
            for row in csv.DictReader(f)
        ]


def write_topics(path: Path, rows: list[TopicRow]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TOPIC_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: getattr(row, field) for field in TOPIC_FIELDS})
    tmp.replace(path)
