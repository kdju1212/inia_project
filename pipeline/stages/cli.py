from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

import typer

from pipeline.core.episode_io import load_episode
from pipeline.core.settings import Settings, load_settings
from pipeline.schemas.episode import Episode


class StageRunner(Protocol):
    def __call__(self, episode_dir: Path, settings: Settings, *, force: bool = False) -> Episode: ...


def load_cli_settings(mock: bool) -> Settings:
    settings = load_settings()
    if mock:
        settings.mock_all = True
    return settings


def stage_app(stage_name: str, runner: StageRunner) -> typer.Typer:
    """`python -m pipeline.stages.<name> --episode episodes/<id>` 형태의 단독 실행 CLI를 만든다."""
    app = typer.Typer(add_completion=False, help=f"{stage_name} 단계를 단독 실행한다.")

    @app.command()
    def main(
        episode: Path = typer.Option(..., "--episode", help="에피소드 폴더 (episodes/<id>)"),
        force: bool = typer.Option(False, "--force", help="이미 done이어도 다시 실행"),
        mock: bool = typer.Option(False, "--mock", help="모든 외부 API를 목으로 대체"),
    ) -> None:
        logging.basicConfig(level=logging.INFO)
        settings = load_cli_settings(mock)
        settings = settings.with_profile(load_episode(episode.resolve()).profile)
        result = runner(episode.resolve(), settings, force=force)
        status = result.stages[stage_name].status
        if status == "failed":
            raise typer.Exit(code=1)
        if status == "held":
            raise typer.Exit(code=2)

    return app
