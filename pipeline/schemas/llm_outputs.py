from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from pipeline.schemas.episode import Chapter, Fact

Verdict = Literal["supported", "soften", "unsupported"]


class ResearchOutput(BaseModel):
    facts: list[Fact]


class ScriptOutput(BaseModel):
    chapters: list[Chapter]
    title_candidates: list[str]
    description: str
    tags: list[str]


class SentenceVerdict(BaseModel):
    sentence_id: str
    verdict: Verdict
    revised_text: str | None = None
    reason: str | None = None


class FactcheckOutput(BaseModel):
    sentence_verdicts: list[SentenceVerdict]
    removed_title_candidates: list[str] = []
