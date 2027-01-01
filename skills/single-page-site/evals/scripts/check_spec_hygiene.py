#!/usr/bin/env python3
"""Read-only check that draft.json has valid top-level structure and a title."""

from __future__ import annotations

import json
from pathlib import Path

ALLOWED_KINDS = frozenset({"article", "comparison", "how_to", "app"})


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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
