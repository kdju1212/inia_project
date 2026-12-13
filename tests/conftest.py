from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Callable

import pytest
from pydantic import BaseModel

from pipeline.clients.mock.llm import MockLLMClient
from pipeline.core.settings import REPO_ROOT, Settings, load_settings

FIXTURES_DIR = Path(__file__).parent / "fixtures"
FIXTURE_TOPIC = "amazon-fc-associate"


@pytest.fixture()
def mock_settings(tmp_path: Path) -> Settings:
    """레포 설정 파일을 tmp_path로 복사한 목 모드 Settings. 실제 data/, episodes/는 건드리지 않는다."""
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    for name in ("config.yaml", "rules.yaml"):
        shutil.copy(REPO_ROOT / name, root / name)
    for name in ("topics.csv", "pricing.yaml"):
        shutil.copy(REPO_ROOT / "data" / name, root / "data" / name)
    settings = load_settings(root)
    settings.mock_all = True
    return settings


@pytest.fixture()
def fixtures_copy(tmp_path: Path) -> Path:
    """일부러 망가뜨릴 수 있는 정답지 픽스처 사본."""
    target = tmp_path / "fixtures"
    shutil.copytree(FIXTURES_DIR, target)
    return target


def edit_fixture(fixtures_dir: Path, filename: str, edit: Callable[[dict], None]) -> None:
    path = fixtures_dir / FIXTURE_TOPIC / filename
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class ScriptedLLM:
    """프롬프트별 호출 횟수를 세고, n번째 호출에 다른 응답을 끼워 넣을 수 있는 목 LLM."""

    def __init__(self, base: MockLLMClient, overrides: dict[str, list[dict | None]] | None = None):
        self.base = base
        self.overrides = overrides or {}
        self.calls: dict[str, int] = {}
        self.variables: dict[str, list[dict]] = {}

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        **kwargs: object,
    ) -> dict:
        n = self.calls.get(prompt_name, 0)
        self.calls[prompt_name] = n + 1
        self.variables.setdefault(prompt_name, []).append(dict(variables))
        queued = self.overrides.get(prompt_name, [])
        if n < len(queued) and queued[n] is not None:
            schema.model_validate(queued[n])
            return queued[n]
        return self.base.complete_json(prompt_name, variables, schema, **kwargs)


def load_fixture(filename: str) -> dict:
    return json.loads((FIXTURES_DIR / FIXTURE_TOPIC / filename).read_text(encoding="utf-8"))
