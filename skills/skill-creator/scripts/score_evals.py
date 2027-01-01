#!/usr/bin/env python3
"""Validate skill evaluation files and score saved baseline vs candidate runs."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import reprlib
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

EVALS_REL_PATH = "evals/cases.json"
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RESERVED_RUN_FILES = frozenset({"answer.md", "meta.json"})
MIN_RUNS_PER_SIDE = 4
ALPHA = 0.05
DEFAULT_BASELINE = "without-skill"
DEFAULT_CANDIDATE = "with-skill"
NOT_ENOUGH_RUNS = f"not enough runs (needs {MIN_RUNS_PER_SIDE} per side)"
SAFE_REPR_LIMIT = 200
OUTPUT_TAIL_BYTES = 4096

# Check type -> required fields (excluding 'type'); json_values also allows optional 'values'.
CHECK_REQ: dict[str, frozenset[str]] = {
    "file_exists": frozenset({"path"}), "script": frozenset({"path"}),
    "answer_contains": frozenset({"text"}), "answer_not_contains": frozenset({"text"}),
    "file_contains": frozenset({"path", "text"}), "file_not_contains": frozenset({"path", "text"}),
    "json_values": frozenset({"path"}),
}

_BOUNDED_REPR = reprlib.Repr()
_BOUNDED_REPR.maxstring = _BOUNDED_REPR.maxother = SAFE_REPR_LIMIT
_BOUNDED_REPR.maxlist = _BOUNDED_REPR.maxdict = 50


class EvalValidationError(ValueError):
    """Raised when evals/cases.json is malformed or a path escapes its root."""


class ScriptExecutionDisabledError(RuntimeError):
    """Raised when script checks exist without --allow-scripts."""


class ScriptExecutionError(RuntimeError):
    """Raised when a configured check script could not start."""


def safe_repr(value: Any, limit: int = SAFE_REPR_LIMIT) -> str:
    """Return a bounded repr() that escapes control characters and surrogates."""
    text = _BOUNDED_REPR.repr(value)
    return text[: max(0, limit - 3)] + "..." if len(text) > limit else text


def _safe_label(text: str) -> str:
    if len(text) <= SAFE_REPR_LIMIT and text.isprintable() and all(not (0xD800 <= ord(c) <= 0xDFFF) for c in text):
        return text
    return safe_repr(text)


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _child_dirs(path: Path) -> set[str]:
    return {ch.name for ch in path.iterdir() if not ch.name.startswith(".") and (ch.is_dir() or ch.is_symlink())}


def load_strict_json(path: Path, label: str) -> Any:
    """Read and parse strict UTF-8 JSON without duplicate keys or NaN/Infinity."""
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {safe_repr(key)}")
            obj[key] = value
        return obj

    def parse_finite_float(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {safe_repr(token)}")
        return value

    def reject_constant(token: str) -> Any:
        raise ValueError(f"non-standard JSON constant {safe_repr(token)}")

    try:
        return json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates,
            parse_float=parse_finite_float, parse_constant=reject_constant,
        )
    except (OSError, UnicodeDecodeError) as exc:
        raise EvalValidationError(f"{label}: could not read file ({exc})") from exc
    except (ValueError, RecursionError) as exc:
        raise EvalValidationError(f"{label}: invalid JSON ({exc})") from exc


def validate_relative_path(raw_path: Any, field: str) -> tuple[str, ...]:
    """Validate a clean relative POSIX path and return its segments."""
    if not isinstance(raw_path, str) or not raw_path:
        raise EvalValidationError(f"{field}: must be a non-empty path string")
    if any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in raw_path):
        raise EvalValidationError(f"{field}: path contains control or surrogate characters")
    is_abs = raw_path.startswith("/") or Path(raw_path).is_absolute() or PureWindowsPath(raw_path).is_absolute()
    if "\\" in raw_path or is_abs:
        raise EvalValidationError(f"{field}: path must be relative POSIX: {safe_repr(raw_path)}")
    parts = raw_path.split("/")
    if any(part in ("", ".", "..") for part in parts) or ":" in parts[0]:
        raise EvalValidationError(f"{field}: path cannot escape or traverse: {safe_repr(raw_path)}")
    return tuple(parts)


def resolve_contained_path(
    root: Path, raw_path: Any, field: str, *, must_exist: bool = False, expect_file: bool = False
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
                raise EvalValidationError(f"{field}: path escapes root: {safe_repr(raw_path)}")
        if must_exist and not target.exists():
            raise EvalValidationError(f"{field}: path does not exist: {safe_repr(raw_path)}")
        if expect_file and not target.is_file():
            raise EvalValidationError(f"{field}: expected a file: {safe_repr(raw_path)}")
    except EvalValidationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise EvalValidationError(f"{field}: invalid path ({_safe_label(str(exc))})") from exc
    return target


def _check_keys(
    obj: dict[str, Any], allowed: set[str] | frozenset[str], required: set[str] | frozenset[str], prefix: str
) -> None:
    if unknown := sorted(set(obj) - set(allowed)):
        raise EvalValidationError(f"{prefix}: unknown field(s): {', '.join(unknown)}")
    if missing := sorted(set(required) - set(obj)):
        raise EvalValidationError(f"{prefix}: missing required field(s): {', '.join(missing)}")


def _validate_check(check: Any, skill_dir: Path, prefix: str, input_names: set[str]) -> dict[str, Any]:
    if not isinstance(check, dict):
        raise EvalValidationError(f"{prefix}: must be a JSON object")
    ctype = check.get("type")
    if not isinstance(ctype, str) or ctype not in CHECK_REQ:
        raise EvalValidationError(f"{prefix}.type: unsupported check type {safe_repr(ctype)}")
    req = CHECK_REQ[ctype]
    opt = frozenset({"values"}) if ctype == "json_values" else frozenset()
    _check_keys(check, {"type"} | req | opt, {"type"} | req, prefix)
    out: dict[str, Any] = {"type": ctype}
    if "path" in req:
        raw_path = check["path"]
        if ctype == "script":
            resolved = resolve_contained_path(skill_dir, raw_path, f"{prefix}.path", must_exist=True, expect_file=True)
            if resolved.suffix != ".py" and not os.access(resolved, os.X_OK):
                raise EvalValidationError(f"{prefix}.path: script must be .py or executable: {safe_repr(raw_path)}")
        else:
            parts = validate_relative_path(raw_path, f"{prefix}.path")
            if ctype == "file_exists" and len(parts) == 1 and parts[0] in (RESERVED_RUN_FILES | input_names):
                raise EvalValidationError(f"{prefix}.path: file_exists on {safe_repr(raw_path)} always passes")
        out["path"] = raw_path
    if "text" in req:
        if not isinstance(check["text"], str) or not check["text"].strip():
            raise EvalValidationError(f"{prefix}.text: must be a non-empty string")
        out["text"] = check["text"]
    if ctype == "json_values":
        values = check.get("values", {})
        if not isinstance(values, dict) or any(not isinstance(k, str) or not k or "" in k.split(".") for k in values):
            raise EvalValidationError(f"{prefix}.values: must be a JSON object with valid dot-path keys")
        out["values"] = values
    return out


def validate_evals_data(data: Any, skill_dir: Path) -> dict[str, Any]:
    """Validate parsed cases.json data against the schema and skill_dir."""
    if not isinstance(data, dict):
        raise EvalValidationError("cases.json: top level must be a JSON object")
    _check_keys(data, {"version", "cases"}, {"version", "cases"}, "cases.json")
    if type(data["version"]) is not int or data["version"] != 1:
        raise EvalValidationError("cases.json.version: must be integer 1")
    if not isinstance(data["cases"], list) or not data["cases"]:
        raise EvalValidationError("cases.json.cases: must be a non-empty list")

    seen_ids: set[str] = set()
    cases: list[dict[str, Any]] = []
    for idx, raw_case in enumerate(data["cases"]):
        prefix = f"cases[{idx}]"
        if not isinstance(raw_case, dict):
            raise EvalValidationError(f"{prefix}: must be a JSON object")
        _check_keys(raw_case, {"id", "prompt", "files", "checks"}, {"id", "prompt", "checks"}, prefix)
        case_id = raw_case["id"]
        if not isinstance(case_id, str) or not CASE_ID_RE.fullmatch(case_id):
            raise EvalValidationError(f"{prefix}.id: invalid case id {safe_repr(case_id)}")
        if case_id in seen_ids:
            raise EvalValidationError(f"{prefix}.id: duplicate case id {safe_repr(case_id)}")
        seen_ids.add(case_id)
        if not isinstance(raw_case["prompt"], str) or not raw_case["prompt"].strip():
            raise EvalValidationError(f"{prefix}.prompt: must be a non-empty string")
        raw_files = raw_case.get("files", [])
        if not isinstance(raw_files, list):
            raise EvalValidationError(f"{prefix}.files: must be a list of paths")
        input_names: set[str] = set()
        for fidx, rel_path in enumerate(raw_files):
            resolve_contained_path(skill_dir, rel_path, f"{prefix}.files[{fidx}]", must_exist=True, expect_file=True)
            fname = rel_path.split("/")[-1]
            if fname in RESERVED_RUN_FILES or fname in input_names:
                reason = "is reserved" if fname in RESERVED_RUN_FILES else "duplicates another input"
                raise EvalValidationError(f"{prefix}.files[{fidx}]: input file name {safe_repr(fname)} {reason}")
            input_names.add(fname)
        raw_checks = raw_case["checks"]
        if not isinstance(raw_checks, list) or not raw_checks:
            raise EvalValidationError(f"{prefix}.checks: must be a non-empty list")
        checks = [_validate_check(c, skill_dir, f"{prefix}.checks[{i}]", input_names) for i, c in enumerate(raw_checks)]
        cases.append({"id": case_id, "prompt": raw_case["prompt"], "files": list(raw_files), "checks": checks})
    return {"version": 1, "cases": cases}


def load_evals_file(skill_dir: Path, *, optional: bool = False) -> dict[str, Any] | None:
    """Load and validate <skill_dir>/evals/cases.json with symlink containment."""
    skill_root = Path(skill_dir).resolve()
    if optional and not _present(skill_root / "evals"):
        return None
    evals_dir = resolve_contained_path(skill_root, "evals", "evals", must_exist=True)
    if not evals_dir.is_dir():
        raise EvalValidationError("evals: expected a directory")
    if optional and not _present(evals_dir / "cases.json"):
        return None
    cases_path = resolve_contained_path(skill_root, EVALS_REL_PATH, EVALS_REL_PATH, must_exist=True, expect_file=True)
    return validate_evals_data(load_strict_json(cases_path, EVALS_REL_PATH), skill_root)


def _json_equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_json_equal(actual[k], expected[k]) for k in actual)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(_json_equal(x, y) for x, y in zip(actual, expected))
    return actual == expected


def _stop_process_group(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _run_script_check(
    skill_root: Path, run_dir: Path, raw_path: str, allow_scripts: bool, timeout: float
) -> tuple[bool, str]:
    if not allow_scripts:
        raise ScriptExecutionDisabledError(f"script checks require --allow-scripts: {raw_path}")
    try:
        script = resolve_contained_path(skill_root, raw_path, "script", must_exist=True, expect_file=True)
    except EvalValidationError as exc:
        raise ScriptExecutionError(str(exc)) from exc
    if script.suffix != ".py" and not os.access(script, os.X_OK):
        raise ScriptExecutionError(f"script {safe_repr(raw_path)} is not executable")

    cmd = [sys.executable, str(script)] if script.suffix == ".py" else [str(script)]
    timed_out, returncode, tail = False, 0, ""
    with tempfile.TemporaryFile(mode="w+b") as out_file:
        proc: subprocess.Popen[bytes] | None = None
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(run_dir.resolve()), stdin=subprocess.DEVNULL, stdout=out_file,
                stderr=subprocess.STDOUT, shell=False, start_new_session=(os.name == "posix"),
            )
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        except OSError as exc:
            raise ScriptExecutionError(f"script {safe_repr(raw_path)} could not start: {exc}") from exc
        finally:
            if proc is not None:
                _stop_process_group(proc)
        if not timed_out and returncode != 0:
            out_file.flush()
            out_file.seek(0, os.SEEK_END)
            out_file.seek(max(0, out_file.tell() - OUTPUT_TAIL_BYTES))
            tail = out_file.read(OUTPUT_TAIL_BYTES).decode("utf-8", errors="replace").strip()
    if timed_out:
        return False, f"timed out after {timeout:g}s"
    if returncode == 0:
        return True, "ok"
    detail = f": {safe_repr(tail[-200:])}" if tail else ""
    if returncode in (126, 127):
        raise ScriptExecutionError(f"script {safe_repr(raw_path)} could not start (exit {returncode}){detail}")
    return False, f"exit {returncode}{detail}"


def _check_text(haystack: str, needle: str, want: bool) -> tuple[bool, str]:
    if (needle in haystack) == want:
        return True, "ok"
    return False, f"{'missing' if want else 'contains'} {safe_repr(needle)}"


def evaluate_check(
    check: dict[str, Any], skill_root: Path, run_dir: Path, answer_text: str,
    *, allow_scripts: bool = False, script_timeout: float = 10.0,
) -> tuple[bool, str]:
    """Evaluate one validated check against a completed run folder."""
    ctype = check["type"]
    if ctype == "script":
        return _run_script_check(skill_root, run_dir, check["path"], allow_scripts, script_timeout)
    if ctype in ("answer_contains", "answer_not_contains"):
        return _check_text(answer_text, check["text"], ctype == "answer_contains")
    try:
        target = resolve_contained_path(run_dir, check["path"], "path", must_exist=True, expect_file=True)
        if ctype == "file_exists":
            return True, "ok"
        if ctype in ("file_contains", "file_not_contains"):
            return _check_text(target.read_text(encoding="utf-8"), check["text"], ctype == "file_contains")
        parsed = load_strict_json(target, check["path"])
    except (EvalValidationError, OSError, UnicodeDecodeError) as exc:
        return False, _safe_label(str(exc)) if isinstance(exc, OSError) else str(exc)
    for dot_path, expected in check["values"].items():
        cur: Any = parsed
        for seg in dot_path.split("."):
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            elif isinstance(cur, list) and seg.isascii() and seg.isdigit() and int(seg) < len(cur):
                cur = cur[int(seg)]
            else:
                return False, f"{_safe_label(dot_path)}: missing or invalid segment {safe_repr(seg)}"
        if not _json_equal(cur, expected):
            exp_s, got_s = safe_repr(expected), safe_repr(cur)
            note = " (they differ after the part shown)" if exp_s == got_s else ""
            return False, f"{_safe_label(dot_path)}: expected {exp_s}, got {got_s}{note}"
    return True, "ok"


def fisher_exact_two_sided(b_pass: int, b_total: int, c_pass: int, c_total: int) -> float:
    """Exact two-sided Fisher test p-value using integer combinations."""
    if b_total <= 0 or c_total <= 0:
        return 1.0
    k = b_pass + c_pass
    w_obs = math.comb(b_total, b_pass) * math.comb(c_total, c_pass)
    num = sum(
        w for x in range(max(0, k - c_total), min(b_total, k) + 1)
        if (w := math.comb(b_total, x) * math.comb(c_total, k - x)) <= w_obs
    )
    return min(1.0, num / math.comb(b_total + c_total, k))


def compare_passes(b_pass: int, b_total: int, c_pass: int, c_total: int) -> dict[str, Any]:
    """Single verdict rule for passes (>= 4 per side, two-sided Fisher p <= 0.05)."""
    if b_total < MIN_RUNS_PER_SIDE or c_total < MIN_RUNS_PER_SIDE:
        return {"verdict": NOT_ENOUGH_RUNS, "p_value": None}
    p_val = fisher_exact_two_sided(b_pass, b_total, c_pass, c_total)
    verdict = "no difference shown"
    if p_val <= ALPHA and c_pass * b_total != b_pass * c_total:
        verdict = "better" if c_pass * b_total > b_pass * c_total else "worse"
    return {"verdict": verdict, "p_value": p_val}


def compare_metric(
    base_vals: Sequence[float], cand_vals: Sequence[float], lower: str, higher: str
) -> dict[str, Any] | None:
    """Single verdict rule for numeric metrics: non-overlapping min..max ranges (>= 4 per side)."""
    if not base_vals and not cand_vals:
        return None
    b_rng = (min(base_vals), max(base_vals)) if base_vals else None
    c_rng = (min(cand_vals), max(cand_vals)) if cand_vals else None
    if len(base_vals) < MIN_RUNS_PER_SIDE or len(cand_vals) < MIN_RUNS_PER_SIDE:
        verdict = NOT_ENOUGH_RUNS
    elif c_rng is not None and b_rng is not None and c_rng[1] < b_rng[0]:
        verdict = lower
    elif c_rng is not None and b_rng is not None and b_rng[1] < c_rng[0]:
        verdict = higher
    else:
        verdict = "no difference shown"
    return {
        "verdict": verdict, "baseline_n": len(base_vals), "candidate_n": len(cand_vals),
        "baseline_range": b_rng, "candidate_range": c_rng,
    }


def compare_sides(
    base_passes: int, base_total: int, cand_passes: int, cand_total: int,
    base_tokens: Sequence[int] = (), cand_tokens: Sequence[int] = (),
    base_seconds: Sequence[float] = (), cand_seconds: Sequence[float] = (),
) -> dict[str, Any]:
    """Compare baseline and candidate independently on passes, tokens, and seconds."""
    return {
        "passes": compare_passes(base_passes, base_total, cand_passes, cand_total),
        "tokens": compare_metric(base_tokens, cand_tokens, "cheaper", "dearer"),
        "seconds": compare_metric(base_seconds, cand_seconds, "faster", "slower"),
    }


def _missing_warning(baseline: str, candidate: str, base_missing: int, cand_missing: int) -> str:
    return (
        f"missing run counts differ ({baseline}: {base_missing}, {candidate}: {cand_missing}); "
        "missing runs may be caused by the skill — inspect or repeat them before trusting this verdict."
    )


def _summarize_side(runs: list[dict[str, Any]]) -> dict[str, Any]:
    comp, miss = [r for r in runs if r["complete"]], [r for r in runs if not r["complete"]]
    return {
        "expected": len(runs), "complete": len(comp), "missing": len(miss),
        "passes": sum(1 for r in comp if r["passed"]),
        "tokens": [r["tokens"] for r in comp if r["tokens"] is not None],
        "seconds": [r["seconds"] for r in comp if r["seconds"] is not None],
        "missing_runs": [(r["id"], r["reason"]) for r in miss],
        "failed_runs": [(r["id"], r["failed"]) for r in comp if not r["passed"]],
    }


def _summarize_metric(cases: list[dict[str, Any]], key: str, lower: str, higher: str) -> str | None:
    if all(case["verdicts"][key] is None for case in cases):
        return None
    vs = [case["verdicts"][key]["verdict"] if case["verdicts"][key] is not None else NOT_ENOUGH_RUNS for case in cases]
    insufficient = vs.count(NOT_ENOUGH_RUNS)
    summary = f"{lower} in {vs.count(lower)} of {len(cases)} cases, {higher} in {vs.count(higher) or 'none'}"
    return f"{summary} ({insufficient} without enough runs)" if insufficient else summary


def _score_one_run(
    side_case_dir: Path | None, results_root: Path, run_id: str, case: dict[str, Any],
    skill_root: Path, allow_scripts: bool, script_timeout: float,
) -> dict[str, Any]:
    try:
        if side_case_dir is None or not _present(side_case_dir / run_id):
            raise ValueError("missing on this side")
        rel_run = (side_case_dir / run_id).relative_to(results_root).as_posix()
        run_dir = resolve_contained_path(results_root, rel_run, "run folder", must_exist=True)
        if not run_dir.is_dir():
            raise ValueError("run path is not a directory")
        if not _present(run_dir / "meta.json"):
            raise ValueError("not marked complete (missing meta.json)")
        meta_path = resolve_contained_path(run_dir, "meta.json", "meta.json", must_exist=True, expect_file=True)
        meta = load_strict_json(meta_path, "meta.json")
        if not isinstance(meta, dict):
            raise ValueError("invalid meta.json (must be a JSON object)")
        if meta.get("status") != "ok":
            detail = "missing status" if "status" not in meta else f"status={safe_repr(meta['status'])}"
            raise ValueError(f"not marked complete ({detail})")
        tokens, seconds = meta.get("tokens"), meta.get("seconds")
        if tokens is not None and (type(tokens) is not int or tokens < 0):
            raise ValueError("invalid meta.json (tokens must be a non-negative integer)")
        if seconds is not None and (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0):
            raise ValueError("invalid meta.json (seconds must be a non-negative finite number)")
        if not _present(run_dir / "answer.md"):
            raise ValueError("missing answer.md")
        ans_path = resolve_contained_path(run_dir, "answer.md", "answer.md", must_exist=True, expect_file=True)
        answer_text = ans_path.read_text(encoding="utf-8")
        if not answer_text.strip():
            raise ValueError("empty answer.md")
    except (ValueError, OSError, OverflowError) as exc:
        reason = _safe_label(str(exc)) if isinstance(exc, OSError) else str(exc)
        return {"id": run_id, "complete": False, "reason": reason}

    failed: list[tuple[str, str]] = []
    for chk in case["checks"]:
        ok, reason = evaluate_check(
            chk, skill_root, run_dir, answer_text, allow_scripts=allow_scripts, script_timeout=script_timeout
        )
        if not ok:
            target = chk["path"] if "path" in chk else chk["text"]
            failed.append((f"{chk['type']}({safe_repr(target)})", reason))
    return {
        "id": run_id, "complete": True, "passed": not failed, "failed": failed,
        "tokens": tokens, "seconds": float(seconds) if seconds is not None else None,
    }


def _score_case(
    case: dict[str, Any], side_dirs: dict[str, Path], results_root: Path, skill_root: Path,
    baseline: str, candidate: str, allow_scripts: bool, script_timeout: float,
) -> dict[str, Any]:
    cid = case["id"]
    case_dirs: dict[str, Path | None] = {baseline: None, candidate: None}
    run_id_set: set[str] = set()
    for side in (baseline, candidate):
        if _present(side_dirs[side] / cid):
            cdir = resolve_contained_path(results_root, f"{side}/{cid}", f"{side}/{cid}", must_exist=True)
            if not cdir.is_dir():
                raise EvalValidationError(f"{side}/{cid}: expected a directory")
            case_dirs[side] = cdir
            run_id_set.update(_child_dirs(cdir))
    run_ids = sorted(run_id_set)
    b_sum, c_sum = [
        _summarize_side([
            _score_one_run(case_dirs[s], results_root, rid, case, skill_root, allow_scripts, script_timeout)
            for rid in run_ids
        ])
        for s in (baseline, candidate)
    ]
    verdicts = compare_sides(
        b_sum["passes"], b_sum["complete"], c_sum["passes"], c_sum["complete"],
        b_sum["tokens"], c_sum["tokens"], b_sum["seconds"], c_sum["seconds"],
    )
    warns = []
    if b_sum["missing"] != c_sum["missing"]:
        warns.append(_missing_warning(baseline, candidate, b_sum["missing"], c_sum["missing"]))
    return {"id": cid, "baseline": b_sum, "candidate": c_sum, "verdicts": verdicts, "warnings": warns}


def _build_overall(
    case_reports: list[dict[str, Any]], baseline: str, candidate: str, unknown_cases: list[str]
) -> dict[str, Any]:
    eligible = [
        c for c in case_reports
        if c["baseline"]["complete"] >= MIN_RUNS_PER_SIDE and c["candidate"]["complete"] >= MIN_RUNS_PER_SIDE
    ]
    pb, nb = sum(c["baseline"]["passes"] for c in eligible), sum(c["baseline"]["complete"] for c in eligible)
    pc, nc = sum(c["candidate"]["passes"] for c in eligible), sum(c["candidate"]["complete"] for c in eligible)
    ov_passes = compare_passes(pb, nb, pc, nc) if eligible else {"verdict": NOT_ENOUGH_RUNS, "p_value": None}

    improved = [
        c["id"] for c in eligible
        if c["candidate"]["passes"] * c["baseline"]["complete"] > c["baseline"]["passes"] * c["candidate"]["complete"]
    ]
    regressed = [
        c["id"] for c in eligible
        if c["candidate"]["passes"] * c["baseline"]["complete"] < c["baseline"]["passes"] * c["candidate"]["complete"]
    ]
    warnings: list[str] = []
    if unknown_cases:
        names = ", ".join(_safe_label(name) for name in unknown_cases)
        warnings.append(f"ignored unknown case folder(s) not in {EVALS_REL_PATH}: {names}.")
    if unequal := [c["id"] for c in eligible if c["baseline"]["complete"] != c["candidate"]["complete"]]:
        warnings.append(
            f"complete run counts differ between sides on {', '.join(unequal)}; pooled passes can reflect case mix."
        )
    tot_bm = sum(c["baseline"]["missing"] for c in case_reports)
    tot_cm = sum(c["candidate"]["missing"] for c in case_reports)
    if tot_bm != tot_cm:
        warnings.append(_missing_warning(baseline, candidate, tot_bm, tot_cm))

    raw_verdict = ov_passes["verdict"]
    if (raw_verdict == "better" and not improved) or (raw_verdict == "worse" and not regressed):
        ov_passes = {"verdict": "no difference shown", "p_value": None}
        warnings.append(
            f"pooled passes pointed {raw_verdict} only from uneven run counts; no eligible case moved {raw_verdict}."
        )
    if ov_passes["verdict"] in ("better", "worse"):
        same_dir = improved if ov_passes["verdict"] == "better" else regressed
        opp_dir = regressed if ov_passes["verdict"] == "better" else improved
        if len(case_reports) > 1 and len(same_dir) == 1:
            warnings.append(f"overall passes verdict is driven by only one case ({same_dir[0]}).")
        if opp_dir:
            warnings.append(f"case(s) moved in the opposite direction: {', '.join(opp_dir)}.")
    elif improved and regressed:
        warnings.append(
            f"cases moved in opposite directions (higher: {', '.join(improved)}; lower: {', '.join(regressed)})."
        )

    return {
        "expected": sum(c["baseline"]["expected"] for c in case_reports), "eligible_cases": len(eligible),
        "baseline_complete": sum(c["baseline"]["complete"] for c in case_reports), "baseline_missing": tot_bm,
        "candidate_complete": sum(c["candidate"]["complete"] for c in case_reports), "candidate_missing": tot_cm,
        "pooled_baseline_passes": pb, "pooled_baseline_complete": nb,
        "pooled_candidate_passes": pc, "pooled_candidate_complete": nc,
        "left_out": [c["id"] for c in case_reports if c not in eligible], "unknown_cases": unknown_cases,
        "passes": ov_passes, "passes_by_case": _summarize_metric(case_reports, "passes", "better", "worse"),
        "tokens": _summarize_metric(case_reports, "tokens", "cheaper", "dearer"),
        "seconds": _summarize_metric(case_reports, "seconds", "faster", "slower"),
        "warnings": warnings, "note": "Repeated runs of one case are not independent evidence about other tasks.",
    }


def score_results(
    skill_dir: Path, results_dir: Path, *, baseline: str = DEFAULT_BASELINE,
    candidate: str = DEFAULT_CANDIDATE, allow_scripts: bool = False, script_timeout: float = 10.0,
) -> dict[str, Any]:
    """Score saved baseline vs candidate runs for a skill and return structured report."""
    skill_root = Path(skill_dir).resolve()
    loaded = load_evals_file(skill_root)
    assert loaded is not None
    cases_cfg = loaded["cases"]
    scripts = sorted({chk["path"] for case in cases_cfg for chk in case["checks"] if chk["type"] == "script"})
    if scripts and not allow_scripts:
        raise ScriptExecutionDisabledError(
            "case file defines script checks (pass --allow-scripts to run them): " + ", ".join(scripts)
        )
    sides = (("baseline", baseline), ("candidate", candidate))
    if baseline == candidate or any(len(validate_relative_path(v, k)) != 1 for k, v in sides):
        raise EvalValidationError("baseline and candidate must be distinct single folder names")
    results_root = Path(results_dir).resolve()
    if not results_root.is_dir():
        raise EvalValidationError(f"results: directory not found: {results_dir}")
    side_dirs = {
        s: resolve_contained_path(results_root, s, f"results.{s}", must_exist=True) for s in (baseline, candidate)
    }
    if any(not d.is_dir() for d in side_dirs.values()):
        raise EvalValidationError("results: baseline and candidate must be directories")

    known_ids = {case["id"] for case in cases_cfg}
    unknown_cases = sorted({name for sdir in side_dirs.values() for name in _child_dirs(sdir) if name not in known_ids})
    case_reports = [
        _score_case(case, side_dirs, results_root, skill_root, baseline, candidate, allow_scripts, script_timeout)
        for case in cases_cfg
    ]
    return {
        "skill": skill_root.name, "baseline": baseline, "candidate": candidate,
        "cases": case_reports, "overall": _build_overall(case_reports, baseline, candidate, unknown_cases),
    }


def _fmt_runs(base: str, cand: str, bc: int, bm: int, cc: int, cm: int, expected: int) -> str:
    if expected == 0:
        return "  Runs: no runs found"
    return (
        f"  Runs: {base} {bc} complete, {bm} missing (of {expected}); "
        f"{cand} {cc} complete, {cm} missing (of {expected})"
    )


def _fmt_passes(p_res: dict[str, Any]) -> str:
    return f"{p_res['verdict']} (p={p_res['p_value']:.4f})" if p_res["p_value"] is not None else str(p_res["verdict"])


def _fmt_range(rng: tuple[float, float] | None, count: int, is_float: bool) -> str:
    if rng is None:
        return "none"
    lo, hi = (f"{rng[0]:.2f}", f"{rng[1]:.2f}") if is_float else (str(int(rng[0])), str(int(rng[1])))
    return f"{lo}..{hi} (n={count})"


def format_report(report: dict[str, Any]) -> str:
    """Render a plain-text evaluation report from score_results()."""
    base, cand = report["baseline"], report["candidate"]
    lines = [
        f"Skill: {_safe_label(report['skill'])}",
        f"Sides: {base} (baseline) vs {cand} (candidate)",
        (
            f"Rule: >= {MIN_RUNS_PER_SIDE} complete runs per side; passes use two-sided Fisher exact test "
            f"(p <= {ALPHA}); tokens/seconds use non-overlapping min..max ranges."
        ),
    ]
    for case in report["cases"]:
        b, c, v = case["baseline"], case["candidate"], case["verdicts"]
        lines.extend([
            "", f"Case: {case['id']}",
            _fmt_runs(base, cand, b["complete"], b["missing"], c["complete"], c["missing"], b["expected"]),
            f"  Passes: {b['passes']}/{b['complete']} vs {c['passes']}/{c['complete']} -> {_fmt_passes(v['passes'])}",
        ])
        for label, key, is_float in (("Tokens", "tokens", False), ("Seconds", "seconds", True)):
            if (m := v[key]) is not None:
                b_rng = _fmt_range(m["baseline_range"], m["baseline_n"], is_float)
                c_rng = _fmt_range(m["candidate_range"], m["candidate_n"], is_float)
                lines.append(f"  {label}: {b_rng} vs {c_rng} -> {m['verdict']}")
        for sname, ssum in ((base, b), (cand, c)):
            if ssum["missing_runs"]:
                miss = ", ".join(f"{_safe_label(r)} ({m})" for r, m in ssum["missing_runs"])
                lines.append(f"  Missing ({sname}): {miss}")
            for rid, fails in ssum["failed_runs"]:
                lines.append(f"  Failed ({sname}/{_safe_label(rid)}): " + "; ".join(f"{l}: {r}" for l, r in fails))
        lines.extend(f"  Warning: {w}" for w in case["warnings"])

    ov = report["overall"]
    pooled = f"(pooled over {ov['eligible_cases']} of {len(report['cases'])} cases)"
    lines.extend([
        "", "Overall",
        _fmt_runs(
            base, cand, ov["baseline_complete"], ov["baseline_missing"],
            ov["candidate_complete"], ov["candidate_missing"], ov["expected"],
        ),
        (
            f"  Passes: {ov['pooled_baseline_passes']}/{ov['pooled_baseline_complete']} vs "
            f"{ov['pooled_candidate_passes']}/{ov['pooled_candidate_complete']} -> {_fmt_passes(ov['passes'])} {pooled}"
        ),
        f"  Passes by case: {ov['passes_by_case']}",
    ])
    for label, key in (("Tokens", "tokens"), ("Seconds", "seconds")):
        if ov[key] is not None:
            lines.append(f"  {label}: {ov[key]}")
    if ov["left_out"]:
        left_out = ", ".join(ov["left_out"])
        lines.append(f"  Left out of overall passes (< {MIN_RUNS_PER_SIDE} complete runs on a side): {left_out}")
    lines.extend(f"  Warning: {w}" for w in ov["warnings"])
    lines.append(f"  Note: {ov['note']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score saved baseline vs candidate skill evaluation runs.")
    for name in ("skill_dir", "results_dir"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--baseline", default=DEFAULT_BASELINE)
    parser.add_argument("--candidate", default=DEFAULT_CANDIDATE)
    parser.add_argument("--allow-scripts", action="store_true", help="Run check scripts listed in evals/cases.json")
    parser.add_argument("--script-timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    try:
        if not math.isfinite(args.script_timeout) or args.script_timeout <= 0:
            raise EvalValidationError("--script-timeout must be a positive finite number")
        report = score_results(
            args.skill_dir, args.results_dir, baseline=args.baseline, candidate=args.candidate,
            allow_scripts=args.allow_scripts, script_timeout=args.script_timeout,
        )
    except (EvalValidationError, ScriptExecutionDisabledError, ScriptExecutionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
