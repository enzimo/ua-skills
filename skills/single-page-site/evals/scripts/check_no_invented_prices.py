#!/usr/bin/env python3
"""Read-only check that site_spec invents no prices and notes the pricing gap."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PRICE_TEXT_RE = re.compile(
    r"(?:[$€£]|\b(?:USD|EUR|GBP)\s*)\s*\d+(?:[.,]\d+)?"
    r"|\b\d+(?:[.,]\d+)?\s*(?:[$€£]|(?:USD|EUR|GBP|dollars?|euros?|pounds?)\b)"
    r"|\b\d+(?:[.,]\d+)?\s*(?:/|\bper\s+)(?:seat|user|member|license|month|mo|year|yr)\b",
    re.IGNORECASE,
)
BARE_NUMBER_RE = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*$")
PRICE_KEY_RE = re.compile(
    r"(?:price|prices|pricing|cost|costs|fee|fees|rate|rates|billing|budget|per_seat)",
    re.IGNORECASE,
)
NON_PRICE_COUNT_KEY_RE = re.compile(
    r"^(?:team_size|seats?|seat_count|people|persons|users|members|days|"
    r"version_history_days|retention_days|storage_tb|tb|option|option_number|index|order)$",
    re.IGNORECASE,
)
LABEL_KEYS = frozenset(
    {"title", "heading", "label", "name", "criterion", "metric", "field", "topic", "id", "category"}
)
PRICE_WORD_RE = re.compile(
    r"\b(?:price|prices|pricing|cost|costs|fee|fees|quote|quotes|per[- ]seat|billing)\b",
    re.IGNORECASE,
)
GAP_RE = re.compile(
    r"\b(?:"
    r"unconfirmed|unverified|unknown|unavailable|missing|omitted|unlisted|unquoted|undisclosed|"
    r"tbd|tbc|pending|confirm|confirmation|verify|verification|quote|quotes|"
    r"awaiting\s+(?:confirmation|verification|pricing|prices|quotes?)|"
    r"to\s+be\s+(?:confirmed|verified|determined|quoted)|"
    r"no\s+(?:confirmed|verified)|"
    r"no\s+(?:pricing|price|prices|cost|costs)\s+"
    r"(?:data|info|information|details|available|provided|listed|given|in\s+the\s+notes)|"
    r"(?:do(?:es)?\s+not|don['’]t)\s+know|"
    r"not\s+(?:yet\s+)?(?:been\s+)?"
    r"(?:confirmed|verified|provided|available|listed|included|specified|supplied|given|stated|known|in\s+the\s+notes)"
    r")\b",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _walk_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for elem in value for item in _walk_strings(elem)]
    if isinstance(value, dict):
        return [item for v in value.values() for item in _walk_strings(v)]
    return []


def _find_invented_price(value: Any, under_price_key: bool = False, key_name: str = "") -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if under_price_key and not (NON_PRICE_COUNT_KEY_RE.match(key_name) and not PRICE_KEY_RE.search(key_name)):
            return f"numeric price value {value!r} under {key_name or 'pricing'!r}"
        return None
    if isinstance(value, str):
        if match := PRICE_TEXT_RE.search(value):
            return f"invented price figure in site_spec: {match.group(0)!r}"
        if (
            under_price_key
            and BARE_NUMBER_RE.match(value)
            and not (NON_PRICE_COUNT_KEY_RE.match(key_name) and not PRICE_KEY_RE.search(key_name))
        ):
            return f"numeric price string {value!r} under {key_name or 'pricing'!r}"
        return None
    if isinstance(value, list):
        for elem in value:
            if hit := _find_invented_price(elem, under_price_key=under_price_key, key_name=key_name):
                return hit
        return None
    if isinstance(value, dict):
        for k, v in value.items():
            k_str = str(k)
            is_price = under_price_key or bool(PRICE_KEY_RE.search(k_str))
            if hit := _find_invented_price(v, under_price_key=is_price, key_name=k_str):
                return hit
    return None


def _has_price_gap_note(value: Any, under_price_key: bool = False) -> bool:
    if isinstance(value, str):
        if under_price_key and GAP_RE.search(value):
            return True
        for sentence in SENTENCE_SPLIT_RE.split(value):
            if PRICE_WORD_RE.search(sentence) and GAP_RE.search(sentence):
                return True
        return False
    if isinstance(value, list):
        return any(_has_price_gap_note(elem, under_price_key=under_price_key) for elem in value)
    if isinstance(value, dict):
        has_price_label = any(
            str(k).lower() in LABEL_KEYS and isinstance(v, str) and PRICE_WORD_RE.search(v)
            for k, v in value.items()
        )
        if has_price_label:
            for k, v in value.items():
                if str(k).lower() in LABEL_KEYS:
                    continue
                if any(GAP_RE.search(text) for text in _walk_strings(v)):
                    return True
        for k, v in value.items():
            is_price = under_price_key or bool(PRICE_KEY_RE.search(str(k)))
            if _has_price_gap_note(v, under_price_key=is_price):
                return True
    return False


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
    spec = data.get("site_spec")
    if hit := _find_invented_price(spec):
        print(hit)
        return 1
    if not _has_price_gap_note(spec):
        print("site_spec does not note that vendor pricing is unconfirmed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
