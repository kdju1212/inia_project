from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")


def decide_privacy(config: dict, rules: dict) -> str:
    """CLAUDE.md 규칙 10: config upload.privacy가 public이고 rules allow_public_upload가 true일 때만 public.
    그 외에는 모두 private."""
    wanted = str(config.get("upload", {}).get("privacy", "private")).strip().lower()
    allowed = rules.get("allow_public_upload") is True
    return "public" if wanted == "public" and allowed else "private"


def parse_hhmm(value: str) -> time:
    hours, minutes = value.strip().split(":")
    return time(int(hours), int(minutes))


def eastern_to_utc(day: date, at: time) -> datetime:
    """미국 동부 기준 날짜+시각을 UTC로 바꾼다 (서머타임 여부는 그 날짜 기준으로 zoneinfo가 판단)."""
    return datetime.combine(day, at, tzinfo=EASTERN).astimezone(timezone.utc)


def first_publish_day(now: datetime, at: time) -> date:
    """오늘(동부 기준) 공개 시각이 아직 안 지났으면 오늘, 지났으면 내일."""
    local_now = now.astimezone(EASTERN)
    if local_now.time() < at:
        return local_now.date()
    return local_now.date() + timedelta(days=1)


def to_iso_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
