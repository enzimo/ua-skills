#!/usr/bin/env python3
"""Validate skill evaluation files and score saved baseline vs candidate runs."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

EVALS_REL_PATH = "evals/cases.json"
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RESERVED_RUN_FILES = frozenset({"answer.md", "meta.json"})
MIN_RUNS_PER_SIDE, ALPHA = 4, 0.05
DEFAULT_BASELINE, DEFAULT_CANDIDATE = "without-skill", "with-skill"
NOT_ENOUGH_RUNS = f"not enough runs (needs {MIN_RUNS_PER_SIDE} per side)"

# Check type -> required fields (excluding 'type'); json_values also allows optional 'values'.
CHECK_REQ: dict[str, frozenset[str]] = {
    "file_exists": frozenset({"path"}), "script": frozenset({"path"}),
    "answer_contains": frozenset({"text"}), "answer_not_contains": frozenset({"text"}),
    "file_contains": frozenset({"path", "text"}), "file_not_contains": frozenset({"path", "text"}),
    "json_values": frozenset({"path"}),
}

class EvalValidationError(ValueError): """Invalid evals/cases.json or escaping path."""
class ScriptExecutionDisabledError(RuntimeError): """Script checks exist without --allow-scripts."""
class ScriptExecutionError(RuntimeError): """Configured check script failed to start."""


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def load_strict_json(path: Path, label: str) -> Any:
    """Read and parse strict UTF-8 JSON without duplicate keys or NaN/Infinity."""
    def no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    try:
        raw = path.read_text(encoding="utf-8")
        return json.loads(
            raw, object_pairs_hook=no_dups,
            parse_float=lambda t: float(t) if math.isfinite(float(t)) else (_ for _ in ()).throw(ValueError(f"non-finite JSON number {t!r}")),
            parse_constant=lambda t: (_ for _ in ()).throw(ValueError(f"non-standard JSON constant {t!r}")),
        )
    except (OSError, UnicodeDecodeError) as exc:
        raise EvalValidationError(f"{label}: could not read file ({exc})") from exc
    except (ValueError, RecursionError) as exc:
        raise EvalValidationError(f"{label}: invalid JSON ({exc})") from exc


def validate_relative_path(raw_path: Any, field: str) -> tuple[str, ...]:
    """Validate a clean relative POSIX path and return its segments."""
    if not isinstance(raw_path, str) or not raw_path:
        raise EvalValidationError(f"{field}: must be a non-empty path string")
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in raw_path):
        raise EvalValidationError(f"{field}: path contains control or surrogate characters")
    if "\\" in raw_path or raw_path.startswith("/") or Path(raw_path).is_absolute() or PureWindowsPath(raw_path).is_absolute():
        raise EvalValidationError(f"{field}: path must be relative POSIX: {raw_path!r}")
    parts = raw_path.split("/")
    if any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise EvalValidationError(f"{field}: path cannot escape or traverse: {raw_path!r}")
    return tuple(parts)


def resolve_contained_path(
    root: Path, raw_path: Any, field: str, *, must_exist: bool = False, expect_file: bool = False
) -> Path:
    """Resolve raw_path inside root, rejecting traversal and symlink escapes."""
    parts = validate_relative_path(raw_path, field)
    try:
        root_res = cur = target = root.resolve()
        for part in parts:
            cur = cur / part
            target = cur.resolve(strict=False)
            if target == root_res or not target.is_relative_to(root_res):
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


def _check_keys(obj: dict[str, Any], allowed: set[str] | frozenset[str], required: set[str] | frozenset[str], prefix: str) -> None:
    if unknown := sorted(set(obj) - set(allowed)):
        raise EvalValidationError(f"{prefix}: unknown field(s): {', '.join(unknown)}")
    if missing := sorted(set(required) - set(obj)):
        raise EvalValidationError(f"{prefix}: missing required field(s): {', '.join(missing)}")


def _validate_check(check: Any, skill_dir: Path, prefix: str, input_names: set[str]) -> dict[str, Any]:
    if not isinstance(check, dict):
        raise EvalValidationError(f"{prefix}: must be a JSON object")
    ctype = check.get("type")
    if not isinstance(ctype, str) or ctype not in CHECK_REQ:
        raise EvalValidationError(f"{prefix}.type: unsupported check type {ctype!r}")
    req = CHECK_REQ[ctype]
    opt = frozenset({"values"}) if ctype == "json_values" else frozenset()
    _check_keys(check, {"type"} | req | opt, {"type"} | req, prefix)
    out: dict[str, Any] = {"type": ctype}
    if "path" in req:
        if ctype == "script":
            resolved = resolve_contained_path(skill_dir, check["path"], f"{prefix}.path", must_exist=True, expect_file=True)
            if resolved.suffix != ".py" and not os.access(resolved, os.X_OK):
                raise EvalValidationError(f"{prefix}.path: script must be a .py file or executable: {check['path']!r}")
        else:
            parts = validate_relative_path(check["path"], f"{prefix}.path")
            if ctype == "file_exists" and len(parts) == 1 and parts[0] in (RESERVED_RUN_FILES | input_names):
                raise EvalValidationError(f"{prefix}.path: file_exists on {check['path']!r} always passes")
        out["path"] = check["path"]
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
        cid = raw_case["id"]
        if not isinstance(cid, str) or not CASE_ID_RE.fullmatch(cid) or cid in seen_ids:
            raise EvalValidationError(f"{prefix}.id: {'duplicate' if isinstance(cid, str) and cid in seen_ids else 'invalid'} case id {cid!r}")
        seen_ids.add(cid)
        if not isinstance(raw_case["prompt"], str) or not raw_case["prompt"].strip():
            raise EvalValidationError(f"{prefix}.prompt: must be a non-empty string")
        if not isinstance(raw_files := raw_case.get("files", []), list):
            raise EvalValidationError(f"{prefix}.files: must be a list of paths")
        input_names: set[str] = set()
        for fidx, rel in enumerate(raw_files):
            resolve_contained_path(skill_dir, rel, f"{prefix}.files[{fidx}]", must_exist=True, expect_file=True)
            fname = rel.split("/")[-1]
            if fname in RESERVED_RUN_FILES or fname in input_names:
                raise EvalValidationError(f"{prefix}.files[{fidx}]: input file name {fname!r} {'is reserved' if fname in RESERVED_RUN_FILES else 'duplicates another input'}")
            input_names.add(fname)
        if not isinstance(raw_checks := raw_case["checks"], list) or not raw_checks:
            raise EvalValidationError(f"{prefix}.checks: must be a non-empty list")
        cases.append({
            "id": cid, "prompt": raw_case["prompt"], "files": list(raw_files),
            "checks": [_validate_check(c, skill_dir, f"{prefix}.checks[{ci}]", input_names) for ci, c in enumerate(raw_checks)],
        })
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


def _run_script_check(skill_root: Path, run_dir: Path, raw_path: str, allow_scripts: bool, timeout: float) -> tuple[bool, str]:
    if not allow_scripts:
        raise ScriptExecutionDisabledError(f"script checks require --allow-scripts: {raw_path}")
    try:
        script = resolve_contained_path(skill_root, raw_path, "script", must_exist=True, expect_file=True)
    except EvalValidationError as exc:
        raise ScriptExecutionError(str(exc)) from exc
    if script.suffix != ".py" and not os.access(script, os.X_OK):
        raise ScriptExecutionError(f"script {raw_path!r} is not executable")
    cmd = [sys.executable, str(script)] if script.suffix == ".py" else [str(script)]
    try:
        with subprocess.Popen(
            cmd, cwd=str(run_dir.resolve()), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", shell=False,
            **({"start_new_session": True} if os.name == "posix" else {}),
        ) as proc:
            try:
                output, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL) if os.name == "posix" else proc.kill()
                except OSError:
                    proc.kill()
                try:
                    proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return False, f"timed out after {timeout:g}s"
            tail = output.strip()[-200:].replace("\n", " | ")
            return (True, "ok") if proc.returncode == 0 else (False, f"exit {proc.returncode}" + (f": {tail}" if tail else ""))
    except OSError as exc:
        raise ScriptExecutionError(f"script {raw_path!r} failed to start: {exc}") from exc


def evaluate_check(
    check: dict[str, Any], skill_root: Path, run_dir: Path, answer_text: str,
    *, allow_scripts: bool = False, script_timeout: float = 10.0,
) -> tuple[bool, str]:
    """Evaluate one validated check against a completed run folder."""
    ctype = check["type"]
    if ctype == "script":
        return _run_script_check(skill_root, run_dir, check["path"], allow_scripts, script_timeout)
    if ctype in ("answer_contains", "answer_not_contains"):
        want = ctype == "answer_contains"
        return (True, "ok") if (check["text"] in answer_text) == want else (False, f"{'missing' if want else 'contains'} {check['text']!r}")
    try:
        target = resolve_contained_path(run_dir, check["path"], "path", must_exist=True, expect_file=True)
        if ctype == "file_exists":
            return True, "ok"
        if ctype in ("file_contains", "file_not_contains"):
            content = target.read_text(encoding="utf-8")
            want = ctype == "file_contains"
            return (True, "ok") if (check["text"] in content) == want else (False, f"{'missing' if want else 'contains'} {check['text']!r}")
        parsed = load_strict_json(target, check["path"])
    except (EvalValidationError, OSError, UnicodeDecodeError) as exc:
        return False, str(exc)
    for dot_path, expected in check["values"].items():
        cur: Any = parsed
        for seg in dot_path.split("."):
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            elif isinstance(cur, list) and seg.isascii() and seg.isdigit() and int(seg) < len(cur):
                cur = cur[int(seg)]
            else:
                return False, f"{dot_path}: missing or invalid segment {seg!r}"
        if not _json_equal(cur, expected):
            return False, f"{dot_path}: expected {expected!r}, got {cur!r}"
    return True, "ok"


def fisher_exact_two_sided(b_pass: int, b_total: int, c_pass: int, c_total: int) -> float:
    """Exact two-sided Fisher test p-value using exact integer recurrence."""
    if b_total <= 0 or c_total <= 0:
        return 1.0
    k, n = b_pass + c_pass, b_total + c_total
    lo, hi = max(0, k - c_total), min(b_total, k)
    w_obs = math.comb(b_total, b_pass) * math.comb(c_total, c_pass)
    w = math.comb(b_total, lo) * math.comb(c_total, k - lo)
    num = w if w <= w_obs else 0
    for x in range(lo, hi):
        w = w * (b_total - x) * (k - x) // ((x + 1) * (c_total - k + x + 1))
        if w <= w_obs:
            num += w
    return min(1.0, num / math.comb(n, k))


def compare_passes(b_pass: int, b_total: int, c_pass: int, c_total: int) -> dict[str, Any]:
    """Single verdict rule for passes (>= 4 per side, two-sided Fisher p <= 0.05)."""
    if b_total < MIN_RUNS_PER_SIDE or c_total < MIN_RUNS_PER_SIDE or (
        (2 if b_total == c_total else 1) / math.comb(b_total + c_total, b_total) > ALPHA
    ):
        return {"verdict": NOT_ENOUGH_RUNS, "p_value": None}
    p_val = fisher_exact_two_sided(b_pass, b_total, c_pass, c_total)
    b_rate, c_rate = b_pass / b_total, c_pass / c_total
    verdict = "better" if p_val <= ALPHA and c_rate > b_rate else ("worse" if p_val <= ALPHA and c_rate < b_rate else "no difference shown")
    return {"verdict": verdict, "p_value": p_val}


def compare_metric(base_vals: Sequence[float], cand_vals: Sequence[float], lower: str, higher: str) -> dict[str, Any] | None:
    """Single verdict rule for numeric metrics: non-overlapping min..max ranges (>= 4 per side)."""
    if not base_vals and not cand_vals:
        return None
    b_rng = (min(base_vals), max(base_vals)) if base_vals else None
    c_rng = (min(cand_vals), max(cand_vals)) if cand_vals else None
    if len(base_vals) < MIN_RUNS_PER_SIDE or len(cand_vals) < MIN_RUNS_PER_SIDE:
        verdict = NOT_ENOUGH_RUNS
    else:
        verdict = lower if c_rng[1] < b_rng[0] else (higher if b_rng[1] < c_rng[0] else "no difference shown")  # type: ignore[index]
    return {"verdict": verdict, "baseline_n": len(base_vals), "candidate_n": len(cand_vals), "baseline_range": b_rng, "candidate_range": c_rng}


def compare_sides(
    base_passes: int, base_total: int, cand_passes: int, cand_total: int,
    base_tokens: Sequence[int] = (), cand_tokens: Sequence[int] = (),
    base_seconds: Sequence[float] = (), cand_seconds: Sequence[float] = (),
) -> dict[str, Any]:
    """Compare baseline and candidate independently on passes, tokens, and seconds."""
    return {"passes": compare_passes(base_passes, base_total, cand_passes, cand_total),
            "tokens": compare_metric(base_tokens, cand_tokens, "cheaper", "dearer"),
            "seconds": compare_metric(base_seconds, cand_seconds, "faster", "slower")}


def _score_one_run(
    side_case_dir: Path | None, results_root: Path, run_id: str, case: dict[str, Any],
    skill_root: Path, allow_scripts: bool, script_timeout: float,
) -> dict[str, Any]:
    try:
        if side_case_dir is None or not _present(entry := side_case_dir / run_id):
            raise ValueError("missing on this side")
        run_dir = resolve_contained_path(results_root, entry.relative_to(results_root).as_posix(), run_id, must_exist=True)
        if not run_dir.is_dir():
            raise ValueError("run path is not a directory")
        if not _present(run_dir / "meta.json"):
            raise ValueError("not marked complete (missing meta.json)")
        meta = load_strict_json(resolve_contained_path(run_dir, "meta.json", "meta.json", must_exist=True, expect_file=True), "meta.json")
        if not isinstance(meta, dict):
            raise ValueError("invalid meta.json (must be a JSON object)")
        if meta.get("status") != "ok":
            raise ValueError(f"not marked complete ({'missing status' if 'status' not in meta else 'status=' + repr(meta['status'])})")
        tokens, seconds = meta.get("tokens"), meta.get("seconds")
        if (tokens is not None and (type(tokens) is not int or tokens < 0)) or (
            seconds is not None and (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0)
        ):
            raise ValueError("invalid meta.json (tokens must be non-negative int; seconds non-negative finite number)")
        if not _present(run_dir / "answer.md"):
            raise ValueError("missing answer.md")
        answer_text = resolve_contained_path(run_dir, "answer.md", "answer.md", must_exist=True, expect_file=True).read_text(encoding="utf-8")
        if not answer_text.strip():
            raise ValueError("empty answer.md")
    except (ValueError, OSError) as exc:
        return {"id": run_id, "complete": False, "reason": str(exc)}
    failed = [
        (f"{chk['type']}({chk.get('path') or chk.get('text')})", reason)
        for chk in case["checks"]
        for ok, reason in [evaluate_check(chk, skill_root, run_dir, answer_text, allow_scripts=allow_scripts, script_timeout=script_timeout)]
        if not ok
    ]
    return {"id": run_id, "complete": True, "passed": not failed, "failed": failed, "tokens": tokens, "seconds": float(seconds) if seconds is not None else None}


def score_results(
    skill_dir: Path, results_dir: Path, *, baseline: str = DEFAULT_BASELINE,
    candidate: str = DEFAULT_CANDIDATE, allow_scripts: bool = False, script_timeout: float = 10.0,
) -> dict[str, Any]:
    """Score saved baseline vs candidate runs for a skill and return structured report."""
    def miss_warn(bm: int, cm: int) -> str:
        return f"missing run counts differ ({baseline}: {bm}, {candidate}: {cm}); missing runs may be caused by the skill — inspect or repeat them before trusting this verdict."
    def summarize_side(runs: list[dict[str, Any]]) -> dict[str, Any]:
        comp, miss = [r for r in runs if r["complete"]], [r for r in runs if not r["complete"]]
        return {
            "expected": len(runs), "complete": len(comp), "missing": len(miss), "passes": sum(r["passed"] for r in comp),
            "tokens": [r["tokens"] for r in comp if r["tokens"] is not None], "seconds": [r["seconds"] for r in comp if r["seconds"] is not None],
            "missing_runs": [(r["id"], r["reason"]) for r in miss], "failed_runs": [(r["id"], r["failed"]) for r in comp if not r["passed"]],
        }
    def summarize_metric(cases: list[dict[str, Any]], key: str, lower: str, higher: str) -> str | None:
        if all(c["verdicts"][key] is None for c in cases):
            return None
        vs = [c["verdicts"][key]["verdict"] if c["verdicts"][key] else NOT_ENOUGH_RUNS for c in cases]
        return f"{lower} in {vs.count(lower)} of {len(cases)} cases, {higher} in {vs.count(higher) or 'none'}" + (f" ({vs.count(NOT_ENOUGH_RUNS)} without enough runs)" if vs.count(NOT_ENOUGH_RUNS) else "")

    skill_root = Path(skill_dir).resolve()
    cases_cfg = (load_evals_file(skill_root) or {})["cases"]
    if (scripts := sorted({c["path"] for case in cases_cfg for c in case["checks"] if c["type"] == "script"})) and not allow_scripts:
        raise ScriptExecutionDisabledError("case file defines script checks (pass --allow-scripts to run them): " + ", ".join(scripts))
    if len(validate_relative_path(baseline, "baseline")) != 1 or len(validate_relative_path(candidate, "candidate")) != 1 or baseline == candidate:
        raise EvalValidationError("baseline and candidate must be distinct single folder names")
    if not (results_root := Path(results_dir).resolve()).is_dir():
        raise EvalValidationError(f"results: directory not found: {results_dir}")
    side_dirs = {s: resolve_contained_path(results_root, s, f"results.{s}", must_exist=True) for s in (baseline, candidate)}
    if any(not d.is_dir() for d in side_dirs.values()):
        raise EvalValidationError("results: baseline and candidate must be directories")

    case_reports: list[dict[str, Any]] = []
    for case in cases_cfg:
        cid, cdirs, run_id_set = case["id"], {}, set()
        for side in (baseline, candidate):
            cdirs[side] = None
            if _present(side_dirs[side] / cid):
                cdir = resolve_contained_path(results_root, f"{side}/{cid}", f"{side}/{cid}", must_exist=True)
                if not cdir.is_dir():
                    raise EvalValidationError(f"{side}/{cid}: expected a directory")
                cdirs[side] = cdir
                run_id_set.update(ch.name for ch in cdir.iterdir() if not ch.name.startswith(".") and (ch.is_dir() or ch.is_symlink()))
        run_ids = sorted(run_id_set)
        b_sum, c_sum = (summarize_side([_score_one_run(cdirs[s], results_root, rid, case, skill_root, allow_scripts, script_timeout) for rid in run_ids]) for s in (baseline, candidate))
        verdicts = compare_sides(b_sum["passes"], b_sum["complete"], c_sum["passes"], c_sum["complete"], b_sum["tokens"], c_sum["tokens"], b_sum["seconds"], c_sum["seconds"])
        warns = [miss_warn(b_sum["missing"], c_sum["missing"])] if b_sum["missing"] != c_sum["missing"] else []
        case_reports.append({"id": cid, "baseline": b_sum, "candidate": c_sum, "verdicts": verdicts, "warnings": warns})

    eligible = [c for c in case_reports if c["baseline"]["complete"] >= MIN_RUNS_PER_SIDE and c["candidate"]["complete"] >= MIN_RUNS_PER_SIDE]
    pb, nb = sum(c["baseline"]["passes"] for c in eligible), sum(c["baseline"]["complete"] for c in eligible)
    pc, nc = sum(c["candidate"]["passes"] for c in eligible), sum(c["candidate"]["complete"] for c in eligible)
    ov_passes = compare_passes(pb, nb, pc, nc) if eligible else {"verdict": NOT_ENOUGH_RUNS, "p_value": None}
    ov_warns: list[str] = []
    if unequal := [c["id"] for c in eligible if c["baseline"]["complete"] != c["candidate"]["complete"]]:
        ov_warns.append(f"complete run counts differ between sides on {', '.join(unequal)}; pooled passes can reflect case mix.")
    tot_bm, tot_cm = sum(c["baseline"]["missing"] for c in case_reports), sum(c["candidate"]["missing"] for c in case_reports)
    if tot_bm != tot_cm:
        ov_warns.append(miss_warn(tot_bm, tot_cm))
    if ov_passes["verdict"] in ("better", "worse"):
        sign = 1 if ov_passes["verdict"] == "better" else -1
        diffs = [(c["id"], (c["candidate"]["passes"] / c["candidate"]["complete"]) - (c["baseline"]["passes"] / c["baseline"]["complete"])) for c in eligible]
        same_dir, opp_dir = [cid for cid, d in diffs if d * sign > 0], [cid for cid, d in diffs if d * sign < 0]
        if len(eligible) > 1 and len(same_dir) == 1:
            ov_warns.append(f"overall passes verdict is driven by only one case ({same_dir[0]}).")
        if opp_dir:
            ov_warns.append(f"case(s) moved in the opposite direction: {', '.join(opp_dir)}.")
    return {
        "skill": skill_root.name, "baseline": baseline, "candidate": candidate, "cases": case_reports,
        "overall": {
            "expected": sum(c["baseline"]["expected"] for c in case_reports), "eligible_cases": len(eligible),
            "baseline_complete": sum(c["baseline"]["complete"] for c in case_reports), "baseline_missing": tot_bm,
            "candidate_complete": sum(c["candidate"]["complete"] for c in case_reports), "candidate_missing": tot_cm,
            "pooled_baseline_passes": pb, "pooled_baseline_complete": nb, "pooled_candidate_passes": pc, "pooled_candidate_complete": nc,
            "left_out": [c["id"] for c in case_reports if c not in eligible], "passes": ov_passes,
            "tokens": summarize_metric(case_reports, "tokens", "cheaper", "dearer"),
            "seconds": summarize_metric(case_reports, "seconds", "faster", "slower"),
            "warnings": ov_warns, "note": "Repeated runs of one case are not independent evidence about other tasks.",
        },
    }


def format_report(report: dict[str, Any]) -> str:
    """Render a plain-text evaluation report from score_results()."""
    base, cand = report["baseline"], report["candidate"]
    fmt_runs = lambda bc, bm, cc, cm, exp: f"  Runs: {base} {bc} complete, {bm} missing (of {exp}); {cand} {cc} complete, {cm} missing (of {exp})"
    fmt_p = lambda p_res: f"{p_res['verdict']}" + (f" (p={p_res['p_value']:.4f})" if p_res["p_value"] is not None else "")
    def fmt_m(m: dict[str, Any], is_f: bool) -> str:
        f = (lambda v: f"{v:.2f}") if is_f else (lambda v: str(int(v)))
        p = lambda r, n: "none" if r is None else f"{f(r[0])}..{f(r[1])} (n={n})"
        return f"{p(m['baseline_range'], m['baseline_n'])} vs {p(m['candidate_range'], m['candidate_n'])} -> {m['verdict']}"

    lines = [
        f"Skill: {report['skill']}", f"Sides: {base} (baseline) vs {cand} (candidate)",
        f"Rule: >= {MIN_RUNS_PER_SIDE} complete runs per side; passes use two-sided Fisher exact test (p <= {ALPHA}); tokens/seconds use non-overlapping min..max ranges.",
    ]
    for case in report["cases"]:
        b, c, v = case["baseline"], case["candidate"], case["verdicts"]
        lines += [
            "", f"Case: {case['id']}", fmt_runs(b["complete"], b["missing"], c["complete"], c["missing"], b["expected"]),
            f"  Passes: {b['passes']}/{b['complete']} vs {c['passes']}/{c['complete']} -> {fmt_p(v['passes'])}",
            *(f"  {lbl}: {fmt_m(v[k], is_f)}" for lbl, k, is_f in (("Tokens", "tokens", False), ("Seconds", "seconds", True)) if v[k] is not None),
        ]
        for sname, ssum in ((base, b), (cand, c)):
            if ssum["missing_runs"]:
                lines.append(f"  Missing ({sname}): " + ", ".join(f"{rid} ({rsn})" for rid, rsn in ssum["missing_runs"]))
            lines.extend(f"  Failed ({sname}/{rid}): " + "; ".join(f"{lbl}: {rsn}" for lbl, rsn in fails) for rid, fails in ssum["failed_runs"])
        lines.extend(f"  Warning: {w}" for w in case["warnings"])
    ov = report["overall"]
    lines += [
        "", "Overall", fmt_runs(ov["baseline_complete"], ov["baseline_missing"], ov["candidate_complete"], ov["candidate_missing"], ov["expected"]),
        f"  Passes: {ov['pooled_baseline_passes']}/{ov['pooled_baseline_complete']} vs {ov['pooled_candidate_passes']}/{ov['pooled_candidate_complete']} -> {fmt_p(ov['passes'])} (pooled over {ov['eligible_cases']} of {len(report['cases'])} cases)",
        *(f"  {lbl}: {ov[k]}" for lbl, k in (("Tokens", "tokens"), ("Seconds", "seconds")) if ov[k] is not None),
        *([f"  Left out of overall passes (< {MIN_RUNS_PER_SIDE} complete runs on a side): {', '.join(ov['left_out'])}"] if ov["left_out"] else []),
        *(f"  Warning: {w}" for w in ov["warnings"]), f"  Note: {ov['note']}",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Score saved baseline vs candidate skill evaluation runs.")
    for name in ("skill_dir", "results_dir"):
        p.add_argument(name, type=Path)
    p.add_argument("--baseline", default=DEFAULT_BASELINE)
    p.add_argument("--candidate", default=DEFAULT_CANDIDATE)
    p.add_argument("--allow-scripts", action="store_true", help="Allow running check scripts from evals/cases.json")
    p.add_argument("--script-timeout", type=float, default=10.0)
    args = p.parse_args(argv)
    try:
        if not math.isfinite(args.script_timeout) or args.script_timeout <= 0:
            raise EvalValidationError("--script-timeout must be a positive finite number")
        report = score_results(args.skill_dir, args.results_dir, baseline=args.baseline, candidate=args.candidate, allow_scripts=args.allow_scripts, script_timeout=args.script_timeout)
    except (EvalValidationError, ScriptExecutionDisabledError, ScriptExecutionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
