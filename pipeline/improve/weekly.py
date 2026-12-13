"""주간 개선 (주 1회). SPEC 8 — improve/weekly.py.

1. 최근 4주 에피소드와 지표를 config 값별로 집계 (카테고리, 제목 패턴, 숏폼 유형, 길이, 훅 길이, config_version)
2. Claude에 집계표 + 현재 config + rules를 주고 변경안 JSON을 받음 (prompts/weekly.md)
3. allowed_keys로 검증: 허용 키, 범위, 주당 변경 수, 변화폭. 위반 항목은 버림
4. 통과 항목만 config.yaml에 반영(주석/순서 보존), version 증가, config_history에 기록
5. 2주 전 변경분 평가 후 필요하면 롤백 (improve/rollback.py)
6. 텔레그램으로 변경 내역과 근거 전송

--dry-run이면 config.yaml, config_history는 그대로 두고 결과를 로그로만 출력한다.
이 모듈이 바꾸는 파일은 config.yaml 하나뿐이다 (CLAUDE.md 규칙 7).

    python -m pipeline.improve.weekly [--dry-run] [--mock]
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import typer

from pipeline.clients import get_client
from pipeline.core.costs import CostRecorder, check_budget
from pipeline.core.db import init_db
from pipeline.core.settings import Settings, load_settings
from pipeline.improve import rollback
from pipeline.improve.allowed_keys import Decision, validate_changes
from pipeline.improve.config_io import apply_changes, load_config_doc
from pipeline.improve.metrics import build_metrics_summary, episode_scores
from pipeline.schemas.llm_outputs import WeeklyOutput

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 28


@dataclass
class WeeklyResult:
    summary: dict
    decisions: list[Decision]
    rollbacks: list[rollback.RollbackDecision] = field(default_factory=list)
    applied_version: int | None = None
    message: str = ""


def _plain(value: Any) -> Any:
    """ruamel 객체를 json으로 보낼 수 있는 기본 타입으로 바꾼다."""
    return json.loads(json.dumps(value, default=str))


def changes_this_week(conn: sqlite3.Connection, today: date) -> int:
    since = (today - timedelta(days=7)).isoformat()
    row = conn.execute(
        "SELECT COUNT(*) FROM config_history WHERE kind = 'change' AND ts >= ?", (since,)
    ).fetchone()
    return int(row[0])


def record_history(conn: sqlite3.Connection, decisions: list[Decision], version: int, config_version: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany(
        "INSERT INTO config_history (ts, version, key, old_value, new_value, reason, kind, config_version) "
        "VALUES (?, ?, ?, ?, ?, ?, 'change', ?)",
        [
            (now, version, d.key, json.dumps(_plain(d.old)), json.dumps(d.new),
             f"{d.reason} | 근거: {d.evidence}".strip(" |"), config_version)
            for d in decisions
        ],
    )
    conn.commit()


def format_message(result: WeeklyResult, dry_run: bool, today: date) -> str:
    accepted = [d for d in result.decisions if d.accepted]
    rejected = [d for d in result.decisions if not d.accepted]
    head = f"[First Day Guide] {today.isoformat()} 주간 개선" + (" (dry-run: 반영 안 함)" if dry_run else "")
    lines = [head, "",
             f"집계: 에피소드 {result.summary['episodes']}개 중 판단 가능 {result.summary['judgeable_episodes']}개 "
             f"({result.summary['period']['from']} ~ {result.summary['period']['to']})", ""]
    lines.append("반영" + ("할" if dry_run else "한") + " 변경:")
    lines += [f"  {d.key}: {d.old} → {d.new}\n    이유: {d.reason}\n    근거: {d.evidence}" for d in accepted] or ["  없음"]
    lines += ["", "버린 변경안:"]
    lines += [f"  {d.key}: {d.old} → {d.new} — {d.verdict}" for d in rejected] or ["  없음"]
    if result.applied_version is not None:
        lines += ["", f"config.yaml version → {result.applied_version}"]
    lines += ["", "2주 전 변경 평가:"] + (rollback.format_decisions(result.rollbacks) or ["  평가할 변경 없음"])
    lines += ["", "참고: 노출수/노출 클릭률은 API 미제공 → YouTube 스튜디오에서 수동 확인"]
    return "\n".join(lines)


def run(
    settings: Settings,
    today: date | None = None,
    dry_run: bool = False,
    clients: dict[str, Any] | None = None,
) -> WeeklyResult:
    today = today or date.today()
    clients = clients or {}
    config_path = settings.repo_root / "config.yaml"
    conn = init_db(settings.db_path)
    try:
        # 1. 집계
        since = today - timedelta(days=LOOKBACK_DAYS)
        summary = build_metrics_summary(episode_scores(settings, conn, since, today), since, today)

        # 2. 변경안 요청
        check_budget(conn, float(settings.config.get("budget", {}).get("daily_usd", 0)))
        llm = clients.get("llm") or get_client("llm", settings)
        doc = load_config_doc(config_path)
        raw = llm.complete_json(
            "weekly",
            {
                "current_config_json": json.dumps(_plain(doc), ensure_ascii=False, indent=2),
                "metrics_summary_json": json.dumps(summary, ensure_ascii=False, indent=2),
                "rules_json": json.dumps(settings.rules, ensure_ascii=False, indent=2),
            },
            WeeklyOutput,
            model=settings.config.get("models", {}).get("llm"),
        )
        CostRecorder(conn, settings.pricing_path, f"weekly_{today:%Y%m%d}", "weekly",
                     enabled=not settings.is_mock("llm")).record_llm(getattr(llm, "last_usage", None))
        proposals = [p.model_dump() for p in WeeklyOutput.model_validate(raw).root]

        # 3. 검증
        decisions = validate_changes(proposals, doc, settings.rules, changes_this_week(conn, today))
        result = WeeklyResult(summary=summary, decisions=decisions)

        # 4. 반영
        accepted = [d for d in decisions if d.accepted]
        if accepted and not dry_run:
            version, config_version = apply_changes(config_path, {d.key: d.new for d in accepted})
            record_history(conn, accepted, version, config_version)
            result.applied_version = version

        # 5. 2주 전 변경 평가/롤백
        result.rollbacks = rollback.evaluate(settings, conn, today)
        if not dry_run:
            rollback.apply_rollbacks(settings, conn, result.rollbacks)

        # 6. 알림
        result.message = format_message(result, dry_run, today)
        if dry_run:
            logger.info("\n%s", result.message)
        else:
            telegram = clients.get("telegram") or get_client("telegram", settings)
            telegram.send(result.message)
        return result
    finally:
        conn.close()


app = typer.Typer(add_completion=False, help="주간 성과로 config.yaml 변경안을 만들고 검증해 반영한다.")


@app.command()
def main(
    dry_run: bool = typer.Option(False, "--dry-run", help="반영하지 않고 변경안만 출력"),
    mock: bool = typer.Option(False, "--mock", help="외부 API를 목으로 대체"),
) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = load_settings()
    settings.mock_all = settings.mock_all or mock
    run(settings, dry_run=dry_run)


if __name__ == "__main__":
    app()
