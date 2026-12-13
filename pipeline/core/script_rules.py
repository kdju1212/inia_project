from __future__ import annotations

import re

from pipeline.schemas.episode import Chapter, Fact

EXPECTED_CHAPTER_COUNT = 9  # Hook ~ Outro 고정 구조
WORDS_PER_MINUTE = 150

_NUMBER_WORDS = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
    r"thirty|forty|forty-five|fifty|sixty|ninety|hundred|half(?:\s+an?)?|a\s+couple\s+of|a\s+dozen"
)
_UNITS = r"minutes?|hours?|days?|weeks?|months?|years?|dollars?|cents?|percent|shifts?|breaks?|pounds?|lbs?|miles?"

# 숫자, 시간, 금액, 기간 표현: 이런 표현이 있는 문장은 근거 fact_ids가 반드시 있어야 한다.
SPECIFIC_INFO_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\d"),
    re.compile(r"\$|\bdollars?\b|\bcents?\b|%|\bpercent\b"),
    re.compile(r"\ba\.m\.|\bp\.m\.|\bo'clock\b|\bnoon\b|\bmidnight\b", re.IGNORECASE),
    re.compile(rf"\b(?:{_NUMBER_WORDS})[\s-]+(?:{_UNITS})\b", re.IGNORECASE),
    re.compile(r"\bper\s+(?:hour|week|shift|day)\b|\bhourly\b|\bovertime\b", re.IGNORECASE),
)

# 1인칭 경험담. "I"는 대문자만 본다.
FIRST_PERSON_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bI(?:'m|'ve|'d|'ll)?\b"),
    re.compile(r"\b(?:my|me|myself|mine)\b", re.IGNORECASE),
)

HEDGE_PATTERN = re.compile(
    r"\bvar(?:y|ies|iable)\b|\bdepend|\bdiffer|\bmay\b|\bmight\b|\bcan change\b|"
    r"\btypically\b|\busually\b|\boften\b|\bmany\b|\bsome\b|\bcheck with\b",
    re.IGNORECASE,
)


# "day 1"처럼 '첫날'을 뜻하는 표현은 사실 근거가 필요한 숫자가 아니다.
_DAY_ONE_PATTERN = re.compile(r"\b(?:day|week)\s+(?:1|one)\b", re.IGNORECASE)


def has_specific_info(text: str) -> bool:
    text = _DAY_ONE_PATTERN.sub("", text)
    return any(p.search(text) for p in SPECIFIC_INFO_PATTERNS)


def has_first_person(text: str) -> bool:
    return any(p.search(text) for p in FIRST_PERSON_PATTERNS)


def target_word_count(target_minutes: float) -> int:
    return int(round(target_minutes * WORDS_PER_MINUTE))


def script_violations(chapters: list[Chapter], facts: list[Fact]) -> list[str]:
    """대본 결과 검증. 재요청할 때 그대로 LLM에 붙여 보낼 수 있는 위반 문장 목록을 돌려준다."""
    violations: list[str] = []
    fact_ids = {f.id for f in facts}

    if len(chapters) != EXPECTED_CHAPTER_COUNT:
        violations.append(
            f"챕터 수가 {len(chapters)}개다. 고정 구조대로 정확히 {EXPECTED_CHAPTER_COUNT}개여야 한다."
        )

    seen: set[str] = set()
    for chapter in chapters:
        if not chapter.sentences:
            violations.append(f"[{chapter.id}] 문장이 없는 챕터다.")
        for sentence in chapter.sentences:
            sid = sentence.id
            if sid in seen:
                violations.append(f"[{sid}] 문장 id가 중복된다.")
            seen.add(sid)

            unknown = [fid for fid in sentence.fact_ids if fid not in fact_ids]
            if unknown:
                violations.append(f"[{sid}] 존재하지 않는 fact_id 참조: {', '.join(unknown)}")
            if not sentence.fact_ids and has_specific_info(sentence.text):
                violations.append(
                    f"[{sid}] 숫자/시간/금액/기간 표현이 있는데 fact_ids가 비어 있다: \"{sentence.text}\""
                )
            if has_first_person(sentence.text):
                violations.append(f"[{sid}] 1인칭 경험담 표현이 있다: \"{sentence.text}\"")
    return violations


def unhedged_location_sentences(chapters: list[Chapter], facts: list[Fact]) -> list[str]:
    """varies_by_location 사실을 인용하면서 완화 표현이 없는 문장 id (팩트체크에서 soften 대상)."""
    varies = {f.id for f in facts if f.varies_by_location}
    return [
        s.id
        for c in chapters
        for s in c.sentences
        if varies.intersection(s.fact_ids) and not HEDGE_PATTERN.search(s.text)
    ]


def facts_prompt_json(facts: list[Fact]) -> str:
    """대본/팩트체크 프롬프트에 넣을 사실 목록. 판단에 필요 없는 출처 URL은 빼고 공백 없이 만들어
    토큰을 줄인다 (무료 LLM의 분당 토큰 한도 대응). 출처는 episode.json과 facts.json에 그대로 남는다."""
    import json

    keep = ("id", "claim", "category", "confidence", "varies_by_location")
    return json.dumps(
        [{k: v for k, v in f.model_dump().items() if k in keep} for f in facts],
        ensure_ascii=False,
        separators=(",", ":"),
    )
