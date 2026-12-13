from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pipeline.core.episode_io import load_episode
from pipeline.core.schedule import EASTERN
from pipeline.schemas.episode import Episode

KST_LABEL = "KST"


def _fmt_publish(iso_z: str | None) -> str:
    if not iso_z:
        return "비공개 업로드 (공개 예약 없음)"
    moment = datetime.fromisoformat(iso_z.replace("Z", "+00:00"))
    et = moment.astimezone(EASTERN)
    kst = moment.astimezone(timezone(timedelta(hours=9)))
    return f"{et:%m/%d %H:%M} ET ({kst:%m/%d %H:%M} {KST_LABEL})"


def long_video_ids(episodes_root: Path) -> list[str]:
    ids = []
    for path in episodes_root.glob("*/episode.json"):
        record = load_episode(path.parent).uploads.get("long")
        if record and record.get("video_id"):
            ids.append(record["video_id"])
    return ids


def recent_long_views(conn: sqlite3.Connection, episodes_root: Path, today: date, days: int = 7) -> int:
    """metrics_daily의 views는 수집일 기준 누적값이다. 영상별로 (최신 누적 − days일 전 누적)을 더한다."""
    since = (today - timedelta(days=days)).isoformat()
    total = 0
    for video_id in long_video_ids(episodes_root):
        latest = conn.execute(
            "SELECT views FROM metrics_daily WHERE video_id = ? AND views IS NOT NULL ORDER BY date DESC LIMIT 1",
            (video_id,),
        ).fetchone()
        if not latest:
            continue
        before = conn.execute(
            "SELECT views FROM metrics_daily WHERE video_id = ? AND views IS NOT NULL AND date <= ? "
            "ORDER BY date DESC LIMIT 1",
            (video_id, since),
        ).fetchone()
        total += int(latest[0]) - (int(before[0]) if before else 0)
    return total


def month_total(conn: sqlite3.Connection, today: date) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE ts LIKE ?", (f"{today:%Y-%m}%",)
    ).fetchone()
    return float(row[0])


def rerun_command(episode_id: str, stage: str) -> str:
    return f"python -m pipeline.run --episode episodes/{episode_id} --from {stage}"


def build_daily_report(
    episode: Episode, conn: sqlite3.Connection, episodes_root: Path, today: date
) -> str:
    lines = [f"[First Day Guide] {today.isoformat()} 일일 리포트", ""]
    lines.append(f"에피소드: {episode.id}")
    lines.append(f"제목: {episode.title or '(미정)'}")

    long = episode.uploads.get("long")
    if long:
        lines.append(f"롱폼: {long.get('url')} — {_fmt_publish(long.get('publish_at'))}")
    else:
        lines.append("롱폼: 업로드하지 않음")
    for short in episode.shorts:
        record = episode.uploads.get(short.id)
        if record:
            lines.append(f"{short.id} ({short.type}): {record.get('url')} — {_fmt_publish(record.get('publish_at'))}")
    instagram = [k for k in episode.uploads if k.startswith("instagram_")]
    if instagram:
        lines.append(f"인스타 릴스: {len(instagram)}개 게시")

    lines += ["", "단계별 비용:"]
    total = 0.0
    for name, stage in episode.stages.items():
        total += stage.cost_usd
        lines.append(f"  {name}: ${stage.cost_usd:.4f} ({stage.status})")
    lines.append(f"  합계: ${total:.4f}")

    problems = [
        f"  {name}: {stage.status} — {stage.error or ''}".rstrip(" —")
        for name, stage in episode.stages.items()
        if stage.status in ("held", "failed")
    ]
    lines += ["", "보류/실패:"] + (problems or ["  없음"])

    lines += [
        "",
        f"최근 7일 롱폼 조회수 합계: {recent_long_views(conn, episodes_root, today):,}",
        "노출수/노출 클릭률: API 미제공 → YouTube 스튜디오에서 수동 확인",
        f"이번 달 누적 비용: ${month_total(conn, today):.2f}",
    ]
    return "\n".join(lines)


def build_failure_report(episode_id: str | None, stage: str, error: str) -> str:
    lines = ["[First Day Guide] 실행 실패", "", f"에피소드: {episode_id or '(생성 전)'}", f"실패 단계: {stage}",
             f"오류: {error[:1500]}"]
    if episode_id:
        lines += ["", "재실행 명령:", rerun_command(episode_id, stage)]
    return "\n".join(lines)


def build_hold_report(episode_id: str, stage: str, reason: str, retrying: bool) -> str:
    tail = "새 주제로 다시 시도합니다." if retrying else "오늘은 더 시도하지 않습니다."
    return "\n".join([
        "[First Day Guide] 에피소드 보류", "", f"에피소드: {episode_id}", f"보류 단계: {stage}",
        f"사유: {reason}", "", tail,
    ])


def build_budget_alert(episode_id: str | None, stage: str, spent: float, limit: float) -> str:
    lines = [
        "[First Day Guide] 일일 예산 초과로 중단",
        "",
        f"오늘 사용액: ${spent:.4f} / 한도 ${limit:.2f}",
        f"멈춘 위치: {stage} 시작 전",
        f"에피소드: {episode_id or '(생성 전)'}",
    ]
    if episode_id:
        lines += ["", "내일 이어서 실행하려면:", rerun_command(episode_id, stage)]
    return "\n".join(lines)
