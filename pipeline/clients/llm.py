from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


class PromptRenderError(Exception):
    """prompts/<name>.md 템플릿에 필요한 변수가 없을 때 발생한다."""


def render_prompt(prompt_name: str, variables: dict[str, object]) -> str:
    """prompts/<prompt_name>.md를 읽어 {{variable}} 자리표시자를 치환한다."""
    template_path = PROMPTS_DIR / f"{prompt_name}.md"
    template = template_path.read_text(encoding="utf-8")

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            raise PromptRenderError(f"프롬프트 템플릿 변수 누락: {key} ({prompt_name}.md)")
        return str(variables[key])

    return re.sub(r"\{\{\s*(\w+)\s*\}\}", _replace, template)


class LLMClient(Protocol):
    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict: ...
