from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

Category = Literal[
    "prep",
    "arrival",
    "orientation",
    "tasks",
    "breaks",
    "pay",
    "end_of_shift",
    "mistakes",
    "other",
]
Confidence = Literal["high", "medium", "low"]
ShortCandidate = Literal["mistake", "packing_list", "tip"]
StageStatus = Literal["pending", "running", "done", "failed", "held"]
Language = Literal["en", "ko"]
VideoFormat = Literal["long", "short"]


class Fact(BaseModel):
    id: str
    claim: str
    category: Category
    sources: list[str]
    source_count: int
    confidence: Confidence
    varies_by_location: bool


class Sentence(BaseModel):
    id: str
    text: str
    fact_ids: list[str]
    image_prompt: str
    emphasis: str | None
    short_candidate: ShortCandidate | None
    start: float | None = None
    end: float | None = None
    image_path: str | None = None


class Chapter(BaseModel):
    id: str
    title: str
    sentences: list[Sentence]
    audio_path: str | None = None


class ShortClip(BaseModel):
    id: str
    type: ShortCandidate
    hook: str
    sentence_ids: list[str]
    caption: str
    render_path: str | None = None
    publish_at: datetime | None = None
    # 따로 내려받는 파일 (episode_dir 기준 경로): clean(자막·음성 없는 영상), voice(음성만), subtitles(.srt)
    extras: dict[str, str] = {}


class StageState(BaseModel):
    status: StageStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    cost_usd: float = 0.0


class Episode(BaseModel):
    id: str
    topic_slug: str
    job_title: str
    company: str | None
    created_at: datetime
    config_version: str
    # 영상 언어와 형식. 기본은 영어 롱폼(+숏폼 클립). "ko"+"short"는 한국어 숏츠 한 편만 만든다.
    language: Language = "en"
    video_format: VideoFormat = "long"
    facts: list[Fact] = []
    chapters: list[Chapter] = []
    shorts: list[ShortClip] = []
    title_candidates: list[str] = []
    title: str | None = None
    description: str | None = None
    tags: list[str] = []
    thumbnail_path: str | None = None
    # 본편 음성을 만든 서비스 (예: "google_tts", "elevenlabs"). 숏폼 훅 음성도 같은 목소리로 만들 때 쓴다.
    tts_provider: str | None = None
    uploads: dict[str, dict] = {}
    stages: dict[str, StageState]
    hold_reason: str | None = None
    # 게이트가 "앞 단계부터 다시"를 요청할 때 그 단계 이름. 실행 흐름(pipeline/flow.py)이 읽고 비운다.
    rerun_request: str | None = None
    # 게이트별 재실행 횟수 (예: {"G2": 1}). 재실행 상한을 episode.json에 남겨 재시작해도 유지되게 한다.
    gate_retries: dict[str, int] = {}

    @property
    def profile(self) -> str | None:
        """config.yaml의 profiles 아래에서 덮어쓸 설정 이름 (예: "ko_short"). 기본 영어 롱폼이면 None."""
        if (self.language, self.video_format) == ("en", "long"):
            return None
        return f"{self.language}_{self.video_format}"

    @property
    def is_short(self) -> bool:
        return self.video_format == "short"

    def all_sentences(self) -> list[Sentence]:
        return [sentence for chapter in self.chapters for sentence in chapter.sentences]

    def sentence_by_id(self, sentence_id: str) -> Sentence:
        for sentence in self.all_sentences():
            if sentence.id == sentence_id:
                return sentence
        raise KeyError(f"문장을 찾을 수 없음: {sentence_id}")

    def total_duration(self) -> float:
        ends = [sentence.end for sentence in self.all_sentences() if sentence.end is not None]
        return max(ends) if ends else 0.0

    def set_stage(
        self,
        name: str,
        status: StageStatus,
        error: str | None = None,
    ) -> None:
        stage = self.stages.get(name) or StageState(status="pending")
        stage.status = status
        now = datetime.now().astimezone()

        if status == "running":
            stage.started_at = now
            stage.finished_at = None
            stage.error = None
        elif status in ("done", "failed", "held"):
            stage.finished_at = now
            stage.error = error

        self.stages[name] = stage
