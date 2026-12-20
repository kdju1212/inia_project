from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from pipeline.clients.llm import NO_COMPANY, LLMUsage, render_prompt

DEFAULT_FIXTURE_TOPIC = "amazon-fc-associate"
_FIXTURE_JOB_TITLE = "Amazon Warehouse Associate"
_FIXTURE_COMPANY = "Amazon"
_CHARS_PER_TOKEN = 4

# prompt_name -> tests/fixtures/<topic>/ 안의 정답지 파일 이름
_FIXTURE_FILES = {
    "research": "facts.json",
    "research_from_results": "facts.json",
    "script": "script.json",
    "script_chapter": "script.json",  # 챕터 하나만 (chapter_number번째)
    "script_meta": "script.json",  # 제목 후보, 설명, 태그만
    "factcheck": "factcheck.json",
    "shorts": "shorts.json",
    "weekly": "weekly.json",
}
# 입력에 따라 답이 정해지는 프롬프트는 픽스처 대신 코드로 만든다.
_DYNAMIC_PROMPTS = ("image_qc", "title_thumb", "translate_ko", "research_corroborate")
# 프로필별 프롬프트(예: script_ko_short)는 tests/fixtures/<폴더>/의 정답지로 답한다.
_PROFILE_FIXTURE_DIRS = {"ko_short": "ko-short"}


def split_profile(prompt_name: str) -> tuple[str, str | None]:
    """"script_ko_short" -> ("script", "ko_short"). 프로필이 없으면 (이름, None)."""
    for profile in _PROFILE_FIXTURE_DIRS:
        suffix = f"_{profile}"
        if prompt_name.endswith(suffix):
            return prompt_name[: -len(suffix)], profile
    return prompt_name, None


def _retarget(value: object, job_title: str, company: str | None) -> object:
    """픽스처가 없는 주제로 실행할 때, amazon-fc-associate 픽스처 안의 직무/회사명 문자열을
    요청받은 주제의 job_title/company로 바꿔서 돌려준다 (내용 자체는 그대로 재사용)."""
    if isinstance(value, str):
        text = value.replace(_FIXTURE_JOB_TITLE, job_title)
        if company:
            text = text.replace(_FIXTURE_COMPANY, company)
        return text
    if isinstance(value, list):
        return [_retarget(v, job_title, company) for v in value]
    if isinstance(value, dict):
        return {k: _retarget(v, job_title, company) for k, v in value.items()}
    return value


class MockLLMClient:
    """tests/fixtures 정답지로 답하는 목 LLM.

    strict_prompts=True면 실제 클라이언트처럼 프롬프트 템플릿을 렌더링해서, 단계가 넘긴 변수가
    빠져 있으면 목 모드에서도 바로 실패하게 한다."""

    def __init__(self, fixtures_dir: Path, strict_prompts: bool = True):
        self.fixtures_dir = fixtures_dir
        self.strict_prompts = strict_prompts
        self.last_usage: LLMUsage | None = None

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict | list:
        base, profile = split_profile(prompt_name)
        if base not in _FIXTURE_FILES and base not in _DYNAMIC_PROMPTS:
            raise NotImplementedError(f"'{prompt_name}' 프롬프트의 목 응답은 정의되지 않았습니다.")

        prompt_chars = len(render_prompt(prompt_name, variables)) if self.strict_prompts else 0

        if profile is not None and base in _FIXTURE_FILES:
            data: object = json.loads(
                (self.fixtures_dir / _PROFILE_FIXTURE_DIRS[profile] / _FIXTURE_FILES[base]).read_text(encoding="utf-8")
            )
        elif prompt_name == "image_qc":
            data = {"pass": True, "reason": "mock: 검수 생략"}
        elif prompt_name == "research_corroborate":
            data = {"supports": []}  # 목 모드: 추가 근거 없음 (정답지 사실의 출처를 그대로 쓴다)
        elif prompt_name == "translate_ko":
            data = {"items": [f"[번역] {t}" for t in json.loads(str(variables.get("texts_json") or "[]"))]}
        elif prompt_name == "title_thumb":
            candidates = json.loads(str(variables.get("title_candidates_json") or "[]"))
            data = {
                "title": candidates[0] if candidates else "",
                "thumbnail_index": 0,
                "reason": "mock: 첫 번째 후보 선택",
            }
        else:
            data = self._fixture(prompt_name, variables)

        schema.model_validate(data)  # 스키마 검증: 실패하면 예외가 그대로 올라간다
        self.last_usage = LLMUsage(
            model=model or "mock",
            input_tokens=prompt_chars // _CHARS_PER_TOKEN,
            output_tokens=len(json.dumps(data)) // _CHARS_PER_TOKEN,
            searches=max_searches if web_search else 0,
        )
        return data  # type: ignore[return-value]

    def _fixture(self, prompt_name: str, variables: dict[str, object]) -> object:
        fixture_file = _FIXTURE_FILES[prompt_name]
        topic_slug = str(variables.get("topic_slug") or DEFAULT_FIXTURE_TOPIC)
        topic_dir = self.fixtures_dir / topic_slug
        if not (topic_dir / fixture_file).exists():
            topic_dir = self.fixtures_dir / DEFAULT_FIXTURE_TOPIC

        raw = json.loads((topic_dir / fixture_file).read_text(encoding="utf-8"))
        if prompt_name == "shorts":
            raw = raw[str(variables.get("short_type") or "tip")]
        if prompt_name == "script_chapter":
            raw = raw["chapters"][int(str(variables.get("chapter_number") or 1)) - 1]
        if prompt_name == "script_meta":
            raw = {k: raw[k] for k in ("title_candidates", "description", "tags")}

        if topic_slug == DEFAULT_FIXTURE_TOPIC:
            return raw
        job_title = str(variables.get("job_title") or _FIXTURE_JOB_TITLE)
        company = variables.get("company")
        has_company = bool(company) and company != NO_COMPANY
        return _retarget(raw, job_title, str(company) if has_company else None)
