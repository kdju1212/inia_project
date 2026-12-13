from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

DEFAULT_FIXTURE_TOPIC = "amazon-fc-associate"
_FIXTURE_JOB_TITLE = "Amazon Warehouse Associate"
_FIXTURE_COMPANY = "Amazon"

# prompt_name -> tests/fixtures/<topic>/ 안의 정답지 파일 이름
_FIXTURE_FILES = {
    "research": "facts.json",
    "script": "script.json",
    "factcheck": "factcheck.json",
}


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
    def __init__(self, fixtures_dir: Path):
        self.fixtures_dir = fixtures_dir

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict:
        fixture_file = _FIXTURE_FILES.get(prompt_name)
        if fixture_file is None:
            raise NotImplementedError(
                f"'{prompt_name}' 프롬프트의 목 응답은 아직 정의되지 않았습니다."
            )

        topic_slug = str(variables.get("topic_slug") or DEFAULT_FIXTURE_TOPIC)
        topic_dir = self.fixtures_dir / topic_slug
        if not (topic_dir / fixture_file).exists():
            topic_dir = self.fixtures_dir / DEFAULT_FIXTURE_TOPIC

        raw = json.loads((topic_dir / fixture_file).read_text(encoding="utf-8"))

        if topic_slug != DEFAULT_FIXTURE_TOPIC:
            job_title = str(variables.get("job_title") or _FIXTURE_JOB_TITLE)
            company = variables.get("company")
            data = _retarget(raw, job_title, str(company) if company else None)
        else:
            data = raw

        schema.model_validate(data)  # 스키마 검증: 실패하면 예외가 그대로 올라간다
        return data
