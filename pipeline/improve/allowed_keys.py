"""자동 개선 에이전트가 바꿀 수 있는 config.yaml 키와 범위 (CLAUDE.md 규칙 7).

여기 없는 키는 전부 거부한다. 특히 models.*, budget.*, upload.privacy는 절대 바꾸지 않는다.
rules.yaml의 improve.max_changes_per_week / max_relative_change도 여기서 적용한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

from pipeline.core.thumbnail import TEXT_STYLES

ValueKind = Literal["number", "int", "choice"]


@dataclass(frozen=True)
class KeyRule:
    kind: ValueKind
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] = ()
    # 1~3처럼 작은 정수는 ±30% 제한으로는 절대 바꿀 수 없으므로 ±1 한 칸 이동은 허용
    unit_step_ok: bool = False


EXACT_KEYS: dict[str, KeyRule] = {
    "script.target_minutes": KeyRule("number", 8, 18),
    "script.hook_seconds": KeyRule("number", 8, 30),
    "shorts.count": KeyRule("int", 1, 3, unit_step_ok=True),
    "thumbnail.text_style": KeyRule("choice", choices=tuple(TEXT_STYLES)),
}
# 가중치 묶음: 이미 config에 있는 하위 키만 바꿀 수 있다 (새 카테고리/유형 추가 금지)
WEIGHT_PREFIXES = ("topics.category_weights.", "shorts.type_weights.", "title.patterns_weight.")
WEIGHT_RULE = KeyRule("number", 0.1, 5.0)
FORBIDDEN_PREFIXES = ("models.", "llm_provider", "budget.", "upload.", "version")


@dataclass
class Decision:
    key: str
    old: Any
    new: Any
    reason: str
    evidence: str
    accepted: bool
    verdict: str  # 통과/거부 사유


def rule_for(key: str) -> KeyRule | None:
    if key in EXACT_KEYS:
        return EXACT_KEYS[key]
    for prefix in WEIGHT_PREFIXES:
        rest = key[len(prefix):]
        if key.startswith(prefix) and rest and "." not in rest:
            return WEIGHT_RULE
    return None


def get_value(config: Any, dotted: str) -> tuple[bool, Any]:
    node = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def set_value(config: Any, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = config
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def check_change(key: str, current: Any, new: Any, max_relative_change: float) -> str | None:
    """바꿀 수 없으면 사유 문자열, 바꿀 수 있으면 None."""
    if key.startswith(FORBIDDEN_PREFIXES):
        return "자동 변경 금지 키"
    rule = rule_for(key)
    if rule is None:
        return "허용 목록에 없는 키"

    if rule.kind == "choice":
        if not isinstance(new, str) or new not in rule.choices:
            return f"허용 값이 아님 (가능: {', '.join(rule.choices)})"
        return "변화 없음" if new == current else None

    if not _is_number(new):
        return "숫자가 아님"
    if rule.kind == "int" and float(new) != int(new):
        return "정수가 아님"
    if rule.min is not None and new < rule.min or rule.max is not None and new > rule.max:
        return f"범위 밖 ({rule.min}~{rule.max})"
    if not _is_number(current):
        return "현재 값이 숫자가 아님"
    if new == current:
        return "변화 없음"
    if current == 0:
        return "현재 값이 0이라 변화율을 계산할 수 없음"
    relative = abs(new - current) / abs(current)
    if relative > max_relative_change + 1e-9 and not (rule.unit_step_ok and abs(new - current) == 1):
        return f"변화폭 초과 ({relative:.0%} > {max_relative_change:.0%})"
    return None


def validate_changes(
    proposals: list[dict],
    config: Any,
    rules: dict,
    already_changed_this_week: int = 0,
) -> list[Decision]:
    """변경안 목록을 검증한다. 순서대로 보고 주당 변경 수 한도에 닿으면 나머지는 거부."""
    improve_rules = rules.get("improve") or {}
    max_changes = int(improve_rules.get("max_changes_per_week", 3))
    max_relative = float(improve_rules.get("max_relative_change", 0.3))

    decisions: list[Decision] = []
    accepted = 0
    seen: set[str] = set()
    for proposal in proposals:
        key = str(proposal.get("key", ""))
        new = proposal.get("new")
        found, current = get_value(config, key)
        if key in seen:
            verdict: str | None = "같은 키를 두 번 변경"
        elif not found:
            if key.startswith(FORBIDDEN_PREFIXES):
                verdict = "자동 변경 금지 키"
            elif rule_for(key) is None:
                verdict = "허용 목록에 없는 키"
            else:
                verdict = "config.yaml에 없는 키"
        else:
            verdict = check_change(key, current, new, max_relative)
        if verdict is None and already_changed_this_week + accepted >= max_changes:
            verdict = f"주당 변경 수 한도({max_changes}) 초과"
        rule = rule_for(key)
        if verdict is None and rule is not None and rule.kind == "int":
            new = int(new)
        decisions.append(Decision(
            key=key,
            old=current,
            new=new,
            reason=str(proposal.get("reason", "")),
            evidence=str(proposal.get("evidence", "")),
            accepted=verdict is None,
            verdict=verdict or "통과",
        ))
        seen.add(key)
        if verdict is None:
            accepted += 1
    return decisions
