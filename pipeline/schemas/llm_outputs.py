from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from pipeline.schemas.episode import Chapter, Fact

Verdict = Literal["supported", "soften", "unsupported"]


class ResearchOutput(BaseModel):
    facts: list[Fact]


class FactSupport(BaseModel):
    fact_id: str
    sources: list[str] = Field(default_factory=list)


class CorroborationOutput(BaseModel):
    """research_corroborate 프롬프트 응답: 이 검색 결과 묶음에서 각 사실을 뒷받침하는 URL."""

    supports: list[FactSupport] = Field(default_factory=list)


class ScriptOutput(BaseModel):
    chapters: list[Chapter]
    title_candidates: list[str]
    description: str
    tags: list[str]


class ScriptMetaOutput(BaseModel):
    """script_meta 프롬프트 응답 (챕터별로 나눠 쓴 대본의 제목 후보, 설명, 태그)."""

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


class ImageQCOutput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    reason: str = ""


class ShortHookOutput(BaseModel):
    hook: str
    caption: str


class TitleThumbOutput(BaseModel):
    title: str
    thumbnail_index: int
    reason: str = ""


class ConfigChangeProposal(BaseModel):
    key: str
    old: Any = None
    new: Any
    reason: str = ""
    evidence: str = ""


class WeeklyOutput(RootModel[list[ConfigChangeProposal]]):
    pass


class TranslationOutput(BaseModel):
    """translate_ko 프롬프트 응답: 입력과 같은 순서의 번역 목록."""

    items: list[str]
