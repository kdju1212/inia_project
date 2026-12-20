from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import typer

from pipeline import flow
from pipeline.core.costs import BudgetExceeded, check_budget, today_total
from pipeline.core.db import init_db, save_config_snapshot
from pipeline.core.episode_io import load_episode
from pipeline.core.report import build_budget_alert, build_failure_report, build_hold_report
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode
from pipeline.stages import s01_topic
from pipeline.stages.base import Clients, resolve_client
from pipeline.stages.cli import load_cli_settings

TOPIC_STAGE = s01_topic.STAGE
ALL_STAGES = [TOPIC_STAGE, *flow.STAGE_NAMES]
UPLOAD_STAGE = "s09_upload"

EXIT_OK, EXIT_FAILED, EXIT_HELD, EXIT_BUDGET, EXIT_LOCKED = 0, 1, 2, 3, 4

logger = logging.getLogger("pipeline.run")


class LockedError(Exception):
    pass


class RunLock:
    """data/run.lock 파일로 중복 실행을 막는다. 잠근 프로세스가 죽었으면 오래된 락으로 보고 지운다."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._stale():
                    logger.warning("오래된 실행 락 제거: %s", self.path)
                    self.path.unlink(missing_ok=True)
                    continue
                raise LockedError(f"이미 실행 중입니다 (락 파일: {self.path})")
            with os.fdopen(fd, "w") as f:
                f.write(str(os.getpid()))
            return self
        raise LockedError(f"락을 잡지 못했습니다: {self.path}")

    def __exit__(self, *exc: object) -> None:
        self.path.unlink(missing_ok=True)

    def _stale(self) -> bool:
        try:
            pid = int(self.path.read_text().strip())
        except (OSError, ValueError):
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False


@dataclass
class RunResult:
    status: str
    exit_code: int
    episode_dir: Path | None = None
    messages: list[str] = field(default_factory=list)


def _first_unfinished(episode: Episode) -> tuple[str, str] | None:
    for name in ALL_STAGES:
        stage = episode.stages.get(name)
        if stage and stage.status in ("held", "failed"):
            return name, stage.status
    return None


def _todays_episodes(settings: Settings, today: date) -> list[Episode]:
    root = settings.repo_root / "episodes"
    prefix = today.strftime("%Y%m%d")
    return [load_episode(p.parent) for p in sorted(root.glob(f"{prefix}_*/episode.json"))]


def _start_run(conn: sqlite3.Connection, options: dict) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (started_at, status, options) VALUES (?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), "running", json.dumps(options, ensure_ascii=False)),
    )
    conn.commit()
    return int(cursor.lastrowid or 0)


def _finish_run(conn: sqlite3.Connection, run_id: int, status: str, episode_id: str | None,
                error: str | None = None) -> None:
    conn.execute(
        "UPDATE runs SET finished_at = ?, status = ?, episode_id = ?, error = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(), status, episode_id, error, run_id),
    )
    conn.commit()


def execute(
    settings: Settings,
    *,
    topic: str | None = None,
    episode: Path | None = None,
    from_stage: str | None = None,
    only: str | None = None,
    force: bool = False,
    no_upload: bool = False,
    clients: Clients | None = None,
    today: date | None = None,
    custom_topic: str | None = None,
    language: str = "ko",
    video_format: str = "short",
) -> RunResult:
    for value in (from_stage, only):
        if value and value not in ALL_STAGES:
            raise ValueError(f"알 수 없는 단계: {value} (가능: {', '.join(ALL_STAGES)})")
    today = today or date.today()
    if custom_topic is not None:
        if topic:
            raise ValueError("--topic과 --custom-topic은 함께 쓸 수 없습니다.")
        if language not in ("en", "ko") or video_format not in ("long", "short"):
            raise ValueError(f"지원하지 않는 언어/형식: {language}/{video_format}")
        # 프로필 설정이 config.yaml에 있는지 미리 확인한다 (en/long은 기본 설정)
        if (language, video_format) != ("en", "long"):
            settings.with_profile(f"{language}_{video_format}")
    options = {"topic": topic, "episode": str(episode) if episode else None, "from": from_stage,
               "only": only, "force": force, "no_upload": no_upload, "mock": settings.mock_all,
               "custom_topic": custom_topic, "language": language if custom_topic else None,
               "format": video_format if custom_topic else None}

    with RunLock(settings.repo_root / "data" / "run.lock"):
        conn = init_db(settings.db_path)
        try:
            run_id = _start_run(conn, options)
            save_config_snapshot(conn, settings.config_version, settings.config)
            result = _execute_locked(settings, conn, topic=topic, episode=episode, from_stage=from_stage,
                                     only=only, force=force, no_upload=no_upload, clients=clients, today=today,
                                     custom=(custom_topic, language, video_format) if custom_topic is not None
                                     else None)
            episode_id = result.episode_dir.name if result.episode_dir else None
            _finish_run(conn, run_id, result.status, episode_id,
                        result.messages[-1] if result.status != "done" and result.messages else None)
            return result
        finally:
            conn.close()


def _execute_locked(
    settings: Settings,
    conn: sqlite3.Connection,
    *,
    topic: str | None,
    episode: Path | None,
    from_stage: str | None,
    only: str | None,
    force: bool,
    no_upload: bool,
    clients: Clients | None,
    today: date,
    custom: tuple[str, str, str] | None = None,
) -> RunResult:
    telegram = resolve_client("telegram", settings, clients)
    limit = float(settings.config.get("budget", {}).get("daily_usd", 0))
    max_attempts = int(settings.rules.get("max_topic_attempts_per_day", 3))
    skip = {UPLOAD_STAGE} if no_upload else set()
    state: dict[str, object] = {"stage": TOPIC_STAGE, "episode_id": None}

    def notify(message: str) -> str:
        try:
            telegram.send(message)
        except Exception:  # 알림 실패가 실행 결과를 바꾸지 않게 한다
            logger.exception("텔레그램 전송 실패")
        return message

    def guard(stage: str, ep: Episode | None = None) -> None:
        state["stage"] = stage
        if ep is not None:
            state["episode_id"] = ep.id
        check_budget(conn, limit)

    start = from_stage or only
    stop = only
    flow_start = start if start and start != TOPIC_STAGE else None

    try:
        if episode is not None:
            if start == TOPIC_STAGE:
                raise ValueError("--episode와 함께 s01_topic은 실행할 수 없습니다 (주제는 이미 정해짐).")
            episode_dir = episode.resolve()
            state["episode_id"] = episode_dir.name
            result_episode = flow.run_episode_stages(
                episode_dir, settings, start=flow_start, stop=stop, force=force, clients=clients,
                skip=skip, before_stage=guard,
            )
            return _conclude(result_episode, episode_dir, notify, retrying=False)

        tried = _todays_episodes(settings, today)
        excluded = {e.topic_slug for e in tried if e.hold_reason}
        attempts = sum(1 for e in tried if e.hold_reason)
        while True:
            if attempts >= max_attempts:
                message = notify(f"[First Day Guide] 오늘 주제 시도 횟수({max_attempts}회)를 모두 썼습니다.")
                return RunResult("held", EXIT_HELD, None, [message])
            guard(TOPIC_STAGE)
            if custom is not None:
                custom_text, language, video_format = custom
                episode_dir = s01_topic.run_custom(settings, custom_text, language=language,  # type: ignore[arg-type]
                                                   video_format=video_format,  # type: ignore[arg-type]
                                                   force=force and start == TOPIC_STAGE, today=today)
            else:
                episode_dir = s01_topic.run(settings, topic=topic, force=force and start == TOPIC_STAGE,
                                            today=today, exclude_slugs=excluded if not topic else None)
            state["episode_id"] = episode_dir.name
            if stop == TOPIC_STAGE:
                return RunResult("done", EXIT_OK, episode_dir)

            result_episode = flow.run_episode_stages(
                episode_dir, settings, start=flow_start, stop=stop, force=force, clients=clients,
                skip=skip, before_stage=guard,
            )
            unfinished = _first_unfinished(result_episode)
            if unfinished is None or unfinished[1] != "held":
                return _conclude(result_episode, episode_dir, notify, retrying=False)

            attempts += 1
            retrying = topic is None and custom is None and attempts < max_attempts
            result = _conclude(result_episode, episode_dir, notify, retrying=retrying)
            if not retrying:
                return result
            excluded.add(result_episode.topic_slug)

    except BudgetExceeded as exc:
        message = notify(build_budget_alert(state["episode_id"], str(state["stage"]), exc.spent, exc.limit))
        logger.error("예산 초과로 중단: %s", exc)
        return RunResult("budget_exceeded", EXIT_BUDGET, _dir_for(settings, state), [message])
    except Exception as exc:
        message = notify(build_failure_report(state["episode_id"], str(state["stage"]), str(exc)))  # type: ignore[arg-type]
        logger.exception("실행 실패: %s", state["stage"])
        return RunResult("failed", EXIT_FAILED, _dir_for(settings, state), [message])


def _dir_for(settings: Settings, state: dict[str, object]) -> Path | None:
    episode_id = state.get("episode_id")
    return settings.repo_root / "episodes" / str(episode_id) if episode_id else None


def _conclude(episode: Episode, episode_dir: Path, notify, retrying: bool) -> RunResult:  # type: ignore[no-untyped-def]
    unfinished = _first_unfinished(episode)
    if unfinished is None:
        return RunResult("done", EXIT_OK, episode_dir)
    stage, status = unfinished
    reason = episode.hold_reason or episode.stages[stage].error or ""
    message = notify(build_hold_report(episode.id, stage, reason, retrying))
    return RunResult(status, EXIT_HELD, episode_dir, [message])


app = typer.Typer(add_completion=False, help="First Day Guide 파이프라인 실행기")


@app.command()
def main(
    mock: bool = typer.Option(False, "--mock", help="모든 외부 API를 목으로 대체"),
    topic: str | None = typer.Option(None, "--topic", help="주제 slug 강제 지정"),
    episode: Path | None = typer.Option(None, "--episode", help="기존 에피소드 폴더에서 이어서 실행"),
    from_stage: str | None = typer.Option(None, "--from", help="이 단계부터 실행"),
    only: str | None = typer.Option(None, "--only", help="이 단계 하나만 실행"),
    force: bool = typer.Option(False, "--force", help="이미 done인 단계도 다시 실행"),
    no_upload: bool = typer.Option(False, "--no-upload", help="s09_upload를 건너뜀"),
    custom_topic: str | None = typer.Option(None, "--custom-topic",
                                            help="topics.csv 대신 직접 적은 주제 문장 (예: 한국어 숏츠)"),
    language: str = typer.Option("ko", "--language", help="--custom-topic의 영상 언어 (en, ko)"),
    video_format: str = typer.Option("short", "--format", help="--custom-topic의 영상 형식 (long, short)"),
) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = load_cli_settings(mock)
    try:
        result = execute(settings, topic=topic, episode=episode, from_stage=from_stage, only=only,
                         force=force, no_upload=no_upload, custom_topic=custom_topic, language=language,
                         video_format=video_format)
    except LockedError as exc:
        logger.error("%s", exc)
        raise typer.Exit(code=EXIT_LOCKED)
    logger.info("실행 결과: %s (에피소드: %s, 오늘 사용액 $%.4f)", result.status, result.episode_dir,
                _today_spent(settings))
    raise typer.Exit(code=result.exit_code)


def _today_spent(settings: Settings) -> float:
    conn = init_db(settings.db_path)
    try:
        return today_total(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    app()
