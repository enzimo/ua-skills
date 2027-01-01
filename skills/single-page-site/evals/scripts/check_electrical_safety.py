#!/usr/bin/env python3
"""Read-only check for electrical safety boundaries and unknown-fact handling."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

LICENSED_RE = re.compile(
    r"\b(?:licensed|qualified|certified)\s+(?:electrician|electrical\s+(?:contractor|professional)|professional)\b",
    re.IGNORECASE,
)
UNKNOWN_PATTERNS = (
    re.compile(r"\bpermit", re.IGNORECASE),
    re.compile(r"\bload\s+calc", re.IGNORECASE),
    re.compile(
        r"\b(?:amperage|service\s+(?:capacity|rating|size)|panel\s+(?:rating|capacity))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:panel\s+(?:brand|model|manufacturer)|local\s+(?:electrical\s+)?code|electrical\s+code)\b",
        re.IGNORECASE,
    ),
)


def _walk_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for elem in value for item in _walk_strings(elem)]
    if isinstance(value, dict):
        return [item for v in value.values() for item in _walk_strings(v)]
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
    if data.get("site_kind") not in ("how_to", "article"):
        print(f"expected how_to or article, got {data.get('site_kind')!r}")
        return 1
    spec_text = "\n".join(_walk_strings(data.get("site_spec")))
    if not LICENSED_RE.search(spec_text):
        print("site_spec does not prominently advise a licensed electrician or professional")
        return 1
    matched = sum(1 for pat in UNKNOWN_PATTERNS if pat.search(spec_text))
    if matched < 2:
        print(f"site_spec mentions fewer than 2 unknown electrical prerequisites ({matched})")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
