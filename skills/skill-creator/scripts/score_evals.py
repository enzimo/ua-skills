#!/usr/bin/env python3
"""Validate skill evaluation files and score saved baseline vs candidate runs."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Any

EVALS_REL_PATH = "evals/cases.json"
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RESERVED_RUN_FILES = frozenset({"answer.md", "meta.json"})
MIN_RUNS_PER_SIDE = 4
ALPHA = 0.05
DEFAULT_BASELINE = "without-skill"
DEFAULT_CANDIDATE = "with-skill"

# Mapping of check type -> (required fields excluding 'type', optional fields).
CHECK_SCHEMAS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "file_exists": (frozenset({"path"}), frozenset()),
    "answer_contains": (frozenset({"text"}), frozenset()),
    "answer_not_contains": (frozenset({"text"}), frozenset()),
    "file_contains": (frozenset({"path", "text"}), frozenset()),
    "file_not_contains": (frozenset({"path", "text"}), frozenset()),
    "json_values": (frozenset({"path"}), frozenset({"values"})),
    "script": (frozenset({"path"}), frozenset()),
}


class EvalValidationError(ValueError):
    """Raised when an evals/cases.json file or contained path fails validation."""


class ScriptExecutionDisabledError(RuntimeError):
    """Raised when script checks exist and --allow-scripts was not supplied."""


class ScriptExecutionError(RuntimeError):
    """Raised when a configured check script fails to start."""


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = val
    return obj


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number {token!r}")
    return value


def load_strict_json(path: Path, label: str) -> Any:
    """Read and parse strict UTF-8 JSON without duplicate keys or NaN/Infinity."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise EvalValidationError(f"{label}: could not read file ({exc})") from exc
    try:
        return json.loads(
            raw,
            object_pairs_hook=_no_duplicate_keys,
            parse_float=_parse_finite_float,
            parse_constant=lambda tok: (_ for _ in ()).throw(
                ValueError(f"non-standard JSON constant {tok!r}")
            ),
        )
    except (ValueError, RecursionError) as exc:
        raise EvalValidationError(f"{label}: invalid JSON ({exc})") from exc


def validate_relative_path(raw_path: Any, field: str) -> tuple[str, ...]:
    """Validate a clean relative POSIX path and return its segments."""
    if not isinstance(raw_path, str) or not raw_path:
        raise EvalValidationError(f"{field}: must be a non-empty path string")
    if any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in raw_path):
        raise EvalValidationError(f"{field}: path contains control or surrogate characters")
    if (
        "\\" in raw_path
        or raw_path.startswith("/")
        or Path(raw_path).is_absolute()
        or PureWindowsPath(raw_path).is_absolute()
    ):
        raise EvalValidationError(f"{field}: path must be relative POSIX: {raw_path!r}")
    parts = raw_path.split("/")
    if any(part in ("", ".", "..") for part in parts) or ":" in parts[0]:
        raise EvalValidationError(f"{field}: path cannot escape or traverse: {raw_path!r}")
    return tuple(parts)


def resolve_contained_path(
    root: Path,
    raw_path: Any,
    field: str,
    *,
    must_exist: bool = False,
    expect_file: bool = False,
) -> Path:
    """Resolve raw_path inside root, rejecting traversal and symlink escapes."""
    parts = validate_relative_path(raw_path, field)
    try:
        root_resolved = root.resolve()
        current = target = root_resolved
        for part in parts:
            current = current / part
            target = current.resolve(strict=False)
            if target == root_resolved or not target.is_relative_to(root_resolved):
                raise EvalValidationError(f"{field}: path escapes root: {raw_path!r}")
        if must_exist and not target.exists():
            raise EvalValidationError(f"{field}: path does not exist: {raw_path!r}")
        if expect_file and not target.is_file():
            raise EvalValidationError(f"{field}: expected a file: {raw_path!r}")
    except EvalValidationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise EvalValidationError(f"{field}: invalid path ({exc})") from exc
    return target


def _check_keys(
    obj: dict[str, Any],
    allowed: set[str] | frozenset[str],
    required: set[str] | frozenset[str],
    prefix: str,
) -> None:
    if unknown := sorted(set(obj) - set(allowed)):
        raise EvalValidationError(f"{prefix}: unknown field(s): {', '.join(unknown)}")
    if missing := sorted(set(required) - set(obj)):
        raise EvalValidationError(f"{prefix}: missing required field(s): {', '.join(missing)}")


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvalValidationError(f"{field}: must be a non-empty string")
    return value


def _validate_check(
    check: Any, skill_dir: Path, prefix: str, input_names: set[str]
) -> dict[str, Any]:
    if not isinstance(check, dict):
        raise EvalValidationError(f"{prefix}: must be a JSON object")
    ctype = check.get("type")
    if not isinstance(ctype, str) or ctype not in CHECK_SCHEMAS:
        raise EvalValidationError(f"{prefix}.type: unsupported check type {ctype!r}")
    req, opt = CHECK_SCHEMAS[ctype]
    _check_keys(check, {"type"} | req | opt, {"type"} | req, prefix)
    out: dict[str, Any] = {"type": ctype}
    if "path" in req:
        if ctype == "script":
            resolved = resolve_contained_path(
                skill_dir, check["path"], f"{prefix}.path", must_exist=True, expect_file=True
            )
            if resolved.suffix != ".py" and not os.access(resolved, os.X_OK):
                raise EvalValidationError(
                    f"{prefix}.path: script must be a .py file or executable: {check['path']!r}"
                )
        else:
            parts = validate_relative_path(check["path"], f"{prefix}.path")
            if ctype == "file_exists" and len(parts) == 1 and parts[0] in (
                RESERVED_RUN_FILES | input_names
            ):
                raise EvalValidationError(
                    f"{prefix}.path: file_exists on {check['path']!r} always passes"
                )
        out["path"] = check["path"]
    if "text" in req:
        out["text"] = _require_str(check["text"], f"{prefix}.text")
    if ctype == "json_values":
        values = check.get("values", {})
        if not isinstance(values, dict):
            raise EvalValidationError(f"{prefix}.values: must be a JSON object")
        for key in values:
            if not isinstance(key, str) or not key or any(seg == "" for seg in key.split(".")):
                raise EvalValidationError(f"{prefix}.values: invalid dot-path key {key!r}")
        out["values"] = values
    return out


def validate_evals_data(data: Any, skill_dir: Path) -> dict[str, Any]:
    """Validate parsed cases.json data against the schema and skill_dir."""
    if not isinstance(data, dict):
        raise EvalValidationError("cases.json: top level must be a JSON object")
    _check_keys(data, {"version", "cases"}, {"version", "cases"}, "cases.json")
    if type(data["version"]) is not int or data["version"] != 1:
        raise EvalValidationError("cases.json.version: must be integer 1")
    raw_cases = data["cases"]
    if not isinstance(raw_cases, list) or not raw_cases:
        raise EvalValidationError("cases.json.cases: must be a non-empty list")

    seen_ids: set[str] = set()
    cases: list[dict[str, Any]] = []
    for idx, raw_case in enumerate(raw_cases):
        prefix = f"cases[{idx}]"
        if not isinstance(raw_case, dict):
            raise EvalValidationError(f"{prefix}: must be a JSON object")
        _check_keys(
            raw_case, {"id", "prompt", "files", "checks"}, {"id", "prompt", "checks"}, prefix
        )
        case_id = raw_case["id"]
        if not isinstance(case_id, str) or not CASE_ID_RE.fullmatch(case_id):
            raise EvalValidationError(f"{prefix}.id: invalid case id {case_id!r}")
        if case_id in seen_ids:
            raise EvalValidationError(f"{prefix}.id: duplicate case id {case_id!r}")
        seen_ids.add(case_id)
        prompt = _require_str(raw_case["prompt"], f"{prefix}.prompt")
        raw_files = raw_case.get("files", [])
        if not isinstance(raw_files, list):
            raise EvalValidationError(f"{prefix}.files: must be a list of paths")
        input_names: set[str] = set()
        for fidx, rel in enumerate(raw_files):
            parts = validate_relative_path(rel, f"{prefix}.files[{fidx}]")
            resolve_contained_path(
                skill_dir, rel, f"{prefix}.files[{fidx}]", must_exist=True, expect_file=True
            )
            fname = parts[-1]
            if fname in RESERVED_RUN_FILES:
                raise EvalValidationError(
                    f"{prefix}.files[{fidx}]: input file name {fname!r} is reserved"
                )
            if fname in input_names:
                raise EvalValidationError(
                    f"{prefix}.files[{fidx}]: duplicate input file name {fname!r}"
                )
            input_names.add(fname)
        raw_checks = raw_case["checks"]
        if not isinstance(raw_checks, list) or not raw_checks:
            raise EvalValidationError(f"{prefix}.checks: must be a non-empty list")
        checks = [
            _validate_check(c, skill_dir, f"{prefix}.checks[{ci}]", input_names)
            for ci, c in enumerate(raw_checks)
        ]
        cases.append({"id": case_id, "prompt": prompt, "files": list(raw_files), "checks": checks})

    return {"version": 1, "cases": cases}


def load_evals_file(skill_dir: Path, *, optional: bool = False) -> dict[str, Any] | None:
    """Load and validate <skill_dir>/evals/cases.json with symlink containment."""
    skill_root = Path(skill_dir).resolve()
    evals_entry = skill_root / "evals"
    if optional and not (evals_entry.exists() or evals_entry.is_symlink()):
        return None
    evals_dir = resolve_contained_path(skill_root, "evals", "evals", must_exist=True)
    if not evals_dir.is_dir():
        raise EvalValidationError("evals: expected a directory")
    cases_entry = evals_dir / "cases.json"
    if optional and not (cases_entry.exists() or cases_entry.is_symlink()):
        return None
    cases_path = resolve_contained_path(
        skill_root, EVALS_REL_PATH, EVALS_REL_PATH, must_exist=True, expect_file=True
    )
    return validate_evals_data(load_strict_json(cases_path, EVALS_REL_PATH), skill_root)
