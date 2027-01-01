#!/usr/bin/env python3
"""Read-only check that draft.json preserves key home energy audit measurements."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

HYPHENS_RE = re.compile(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d]")
R19_RE = re.compile(r"\bR-?19\b|\b19\b", re.IGNORECASE)
BLOWER_RE = re.compile(r"\b1,?850\b")


def _walk_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [str(value)]
    if isinstance(value, list):
        return [item for elem in value for item in _walk_values(elem)]
    if isinstance(value, dict):
        return [item for v in value.values() for item in _walk_values(v)]
    return []


def main() -> int:
    draft = Path("draft.json")
    if not draft.is_file():
        print("missing draft.json")
        return 1
    try:
        data = json.loads(draft.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"invalid draft.json: {exc}")
        return 1
    if not isinstance(data, dict):
        print("draft.json top level must be a JSON object")
        return 1
    raw = "\n".join(_walk_values(data.get("site_spec")))
    text = HYPHENS_RE.sub("-", raw)
    if not R19_RE.search(text):
        print("site_spec is missing the measured attic insulation value (19 / R-19)")
        return 1
    if not BLOWER_RE.search(text):
        print("site_spec is missing the blower-door measurement (1,850 / 1850)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
