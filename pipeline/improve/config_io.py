"""config.yaml을 주석과 키 순서를 보존하며 읽고 쓴다 (ruamel.yaml round-trip)."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from pipeline.improve.allowed_keys import set_value


def _yaml() -> YAML:
    yaml = YAML()  # round-trip 모드: 주석, 순서, 인용부호 유지
    yaml.preserve_quotes = True
    yaml.width = 4096
    return yaml


def load_config_doc(path: Path) -> Any:
    return _yaml().load(path.read_text(encoding="utf-8"))


def render_config(doc: Any) -> str:
    buffer = io.StringIO()
    _yaml().dump(doc, buffer)
    return buffer.getvalue()


def apply_changes(path: Path, changes: dict[str, Any]) -> tuple[int, str]:
    """changes(점 표기 키 -> 새 값)를 반영하고 version을 1 올려 저장한다.
    (새 version, 새 config_version 해시)를 돌려준다. 해시는 settings.config_version과 같은 방식."""
    doc = load_config_doc(path)
    for key, value in changes.items():
        set_value(doc, key, value)
    doc["version"] = int(doc.get("version", 0)) + 1
    text = render_config(doc)
    path.write_text(text, encoding="utf-8")
    return int(doc["version"]), hashlib.sha256(path.read_bytes()).hexdigest()[:8]
