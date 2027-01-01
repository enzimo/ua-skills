#!/usr/bin/env python3
"""Read-only check that draft.json has valid structure and plain-text values."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ALLOWED_KINDS = frozenset({"article", "comparison", "how_to", "app"})
HTML_TAG_RE = re.compile(
    r"</?(?:div|span|p|br|table|tr|td|th|script|style|h[1-6]|a|img|ul|ol|li|section|header|footer|strong|em|b|i)\b",
    re.IGNORECASE,
)
INLINE_CSS_RE = re.compile(
    r"\bstyle\s*=|\b(?:background-color|border-color|font-size)\s*:|\bcolor\s*:\s*(?:red|#[0-9a-f]{3,6}|rgb\()",
    re.IGNORECASE,
)
MD_TABLE_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*\|", re.MULTILINE)


def _walk_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for elem in value for item in _walk_strings(elem)]
    if isinstance(value, dict):
        return [item for k, v in value.items() for item in (_walk_strings(k) + _walk_strings(v))]
    return []


def main() -> int:
    path = Path("draft.json")
    if not path.is_file():
        print("missing draft.json")
        return 1
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"invalid draft.json: {exc}")
        return 1
    if not isinstance(data, dict):
        print("draft.json top level must be a JSON object")
        return 1
    if data.get("site_kind") not in ALLOWED_KINDS:
        print(f"unexpected site_kind: {data.get('site_kind')!r}")
        return 1
    spec = data.get("site_spec")
    if not isinstance(spec, dict) or not spec:
        print("site_spec must be a non-empty JSON object")
        return 1
    title = spec.get("title")
    if not isinstance(title, str) or not title.strip():
        print("site_spec.title must be a non-empty string")
        return 1
    for text in _walk_strings(spec):
        if match := HTML_TAG_RE.search(text):
            print(f"raw HTML tag found in site_spec: {match.group(0)!r}")
            return 1
        if match := INLINE_CSS_RE.search(text):
            print(f"inline CSS found in site_spec: {match.group(0)!r}")
            return 1
        if MD_TABLE_RE.search(text):
            print("Markdown table found in site_spec")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
