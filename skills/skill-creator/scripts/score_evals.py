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
MIN_RUNS_PER_SIDE, ALPHA = 4, 0.05
DEFAULT_BASELINE, DEFAULT_CANDIDATE = "without-skill", "with-skill"
NOT_ENOUGH_RUNS = f"not enough runs (needs {MIN_RUNS_PER_SIDE} per side)"
SAFE_REPR_LIMIT, OUTPUT_TAIL_BYTES = 200, 4096
MAX_PATH_LEN, MAX_JSON_DEPTH, MAX_LIST_INDEX = 512, 64, 100_000
MAX_TOKENS, MAX_SECONDS = 10**18, 1e9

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

def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise EvalValidationError(msg)


def configure_safe_streams() -> None:
    """Prevent UnicodeEncodeError on non-UTF-8 stdout/stderr streams."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (OSError, ValueError):
                pass

def safe_text(value: Any, *, limit: int = SAFE_REPR_LIMIT, quoted: bool = False) -> str:
    """Return bounded, printable text safe to encode on active output streams."""
    is_plain = not quoted and isinstance(value, str) and len(value) <= limit and value.isprintable()
    text = value if is_plain else _BOUNDED_REPR.repr(value)
    if not text.isprintable():
        text = repr(text)
    for enc in {getattr(s, "encoding", None) for s in (sys.stdout, sys.stderr)} - {None}:
        try:
            text.encode(enc)
        except UnicodeEncodeError:
            text = text.encode(enc, errors="backslashreplace").decode(enc)
        except LookupError:
            text = ascii(text)
    return text[: max(0, limit - 3)] + "..." if len(text) > limit else text

def _q(value: Any) -> str:
    return safe_text(value, quoted=True)

def _safe_join(items: Sequence[str], *, quoted: bool = True, max_items: int = 10) -> str:
    shown = [safe_text(item, limit=60, quoted=quoted) for item in items[:max_items]]
    if len(items) > max_items:
        shown.append(f"... (+{len(items) - max_items} more)")
    return safe_text(", ".join(shown), limit=SAFE_REPR_LIMIT * 3)

def _present(path: Path, label: str) -> bool:
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        raise EvalValidationError(f"{safe_text(label)}: could not inspect ({safe_text(str(exc))})") from exc

def _resolve_no_loop(path: Path) -> Path:
    try:
        return path.resolve(strict=True)
    except FileNotFoundError:
        return path.resolve(strict=False)

def _resolve_dir(path: Path, label: str) -> Path:
    try:
        resolved = Path(path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise EvalValidationError(
            f"{safe_text(label)}: could not open {safe_text(str(path))} ({safe_text(str(exc))})"
        ) from exc
    _require(resolved.is_dir(), f"{safe_text(label)}: directory not found: {safe_text(str(path))}")
    return resolved

def _child_dirs(path: Path, label: str) -> set[str]:
    try:
        with os.scandir(path) as entries:
            return {
                e.name for e in entries
                if not e.name.startswith(".") and (e.is_symlink() or e.is_dir(follow_symlinks=False))
            }
    except OSError as exc:
        raise EvalValidationError(f"{safe_text(label)}: could not read directory ({safe_text(str(exc))})") from exc


def load_strict_json(path: Path, label: str) -> Any:
    """Read strict UTF-8 JSON without duplicate keys, NaN/Infinity, or deep nesting."""
    safe_lbl = safe_text(label)

    def no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {_q(k)}")
            obj[k] = v
        return obj

    def finite_float(tok: str) -> float:
        val = float(tok)
        if not math.isfinite(val):
            raise ValueError(f"non-finite JSON number {_q(tok)}")
        return val

    try:
        parsed = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=no_dups, parse_float=finite_float,
            parse_constant=lambda tok: (_ for _ in ()).throw(ValueError(f"non-standard JSON constant {_q(tok)}")),
        )
    except (OSError, UnicodeDecodeError) as exc:
        raise EvalValidationError(f"{safe_lbl}: could not read file ({safe_text(str(exc))})") from exc
    except (ValueError, RecursionError) as exc:
        raise EvalValidationError(f"{safe_lbl}: invalid JSON ({safe_text(str(exc))})") from exc

    stack: list[tuple[Any, int]] = [(parsed, 1)]
    while stack:
        node, depth = stack.pop()
        _require(depth <= MAX_JSON_DEPTH, f"{safe_lbl}: JSON nesting exceeds limit ({MAX_JSON_DEPTH})")
        kids = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        stack.extend((v, depth + 1) for v in kids if isinstance(v, (dict, list)))
    return parsed


def validate_relative_path(raw_path: Any, field: str) -> tuple[str, ...]:
    """Validate a clean relative POSIX path and return its segments."""
    _require(isinstance(raw_path, str) and bool(raw_path), f"{field}: must be a non-empty path string")
    _require(len(raw_path) <= MAX_PATH_LEN, f"{field}: path exceeds {MAX_PATH_LEN} chars: {_q(raw_path)}")
    _require(raw_path.isprintable(), f"{field}: path contains non-printable characters")
    is_abs = raw_path.startswith("/") or Path(raw_path).is_absolute() or PureWindowsPath(raw_path).is_absolute()
    _require("\\" not in raw_path and not is_abs, f"{field}: path must be relative POSIX: {_q(raw_path)}")
    parts = raw_path.split("/")
    _require(not any(p in ("", ".", "..") for p in parts) and ":" not in parts[0],
             f"{field}: path cannot escape or traverse: {_q(raw_path)}")
    return tuple(parts)


def resolve_contained_path(
    root: Path, raw_path: Any, field: str, *, must_exist: bool = False, expect_file: bool = False
) -> Path:
    """Resolve raw_path inside root, rejecting traversal, loops, and symlink escapes."""
    parts = validate_relative_path(raw_path, field)
    try:
        root_res = root.resolve(strict=True)
        cur = target = root_res
        for part in parts:
            cur = cur / part
            target = _resolve_no_loop(cur)
            _require(target != root_res and target.is_relative_to(root_res),
                     f"{field}: path escapes root: {_q(raw_path)}")
        _require(not must_exist or target.exists(), f"{field}: path does not exist: {_q(raw_path)}")
        _require(not expect_file or target.is_file(), f"{field}: expected a file: {_q(raw_path)}")
    except EvalValidationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise EvalValidationError(f"{field}: invalid path ({safe_text(str(exc))})") from exc
    return target


def _verify_run_dir_links(run_dir: Path) -> None:
    """Reject symlinks inside run_dir that leave it, target run_dir itself, or loop."""
    def on_err(exc: OSError) -> None:
        raise ValueError(f"unreadable path in run folder ({safe_text(str(exc))})") from exc

    for dirpath, dirnames, filenames in os.walk(run_dir, followlinks=False, onerror=on_err):
        for name in (*dirnames, *filenames):
            entry = Path(dirpath) / name
            if not entry.is_symlink():
                continue
            rel = _q(entry.relative_to(run_dir).as_posix())
            try:
                raw, target = Path(os.readlink(entry)), _resolve_no_loop(entry)
                ok = (not raw.is_absolute() or raw.is_relative_to(run_dir)) and (
                    target != run_dir and target.is_relative_to(run_dir)
                )
                if ok:
                    cur = run_dir if raw.is_absolute() else entry.parent.resolve(strict=True)
                    for part in (raw.relative_to(run_dir).parts if raw.is_absolute() else raw.parts):
                        cur = (cur / part).resolve(strict=False)
                        if cur != run_dir and not cur.is_relative_to(run_dir):
                            ok = False
                            break
                _require(ok, f"symlink escapes run folder: {rel}")
            except ValueError:
                raise
            except (OSError, RuntimeError) as exc:
                raise ValueError(f"invalid symlink {rel} ({safe_text(str(exc))})") from exc


def _check_keys(
    obj: dict[str, Any], allowed: set[str] | frozenset[str], required: set[str] | frozenset[str], prefix: str
) -> None:
    if unknown := sorted(set(obj) - set(allowed)):
        raise EvalValidationError(f"{prefix}: unknown field(s): {_safe_join(unknown, quoted=True)}")
    if missing := sorted(set(required) - set(obj)):
        raise EvalValidationError(f"{prefix}: missing required field(s): {', '.join(missing)}")


def _validate_check(check: Any, skill_dir: Path, prefix: str, input_names: set[str]) -> dict[str, Any]:
    _require(isinstance(check, dict), f"{prefix}: must be a JSON object")
    ctype = check.get("type")
    _require(isinstance(ctype, str) and ctype in CHECK_REQ, f"{prefix}.type: unsupported check type {_q(ctype)}")
    req = CHECK_REQ[ctype]
    _check_keys(check, {"type"} | req | ({"values"} if ctype == "json_values" else set()), {"type"} | req, prefix)
    out: dict[str, Any] = {"type": ctype}
    if "path" in req:
        raw_path = check["path"]
        if ctype == "script":
            resolved = resolve_contained_path(skill_dir, raw_path, f"{prefix}.path", must_exist=True, expect_file=True)
            _require(resolved.suffix == ".py" or os.access(resolved, os.X_OK),
                     f"{prefix}.path: must be .py or executable: {_q(raw_path)}")
        else:
            parts = validate_relative_path(raw_path, f"{prefix}.path")
            hint = " (use answer_contains/answer_not_contains)" if parts[0].casefold() == "answer.md" else ""
            _require(not (len(parts) == 1 and parts[0].casefold() in RESERVED_RUN_FILES),
                     f"{prefix}.path: {_q(raw_path)} is reserved{hint}")
            _require(not (ctype == "file_exists" and len(parts) == 1 and parts[0] in input_names),
                     f"{prefix}.path: file_exists on {_q(raw_path)} always passes")
        out["path"] = raw_path
    if "text" in req:
        _require(isinstance(check["text"], str) and bool(check["text"].strip()), f"{prefix}.text: must be non-empty")
        out["text"] = check["text"]
    if ctype == "json_values":
        values = check.get("values", {})
        ok = isinstance(values, dict) and all(
            isinstance(k, str) and 0 < len(k) <= MAX_PATH_LEN and "" not in k.split(".")
            and k.count(".") < MAX_JSON_DEPTH for k in values
        )
        _require(ok, f"{prefix}.values: must be a JSON object with valid dot-path keys")
        out["values"] = values
    return out


def validate_evals_data(data: Any, skill_dir: Path) -> dict[str, Any]:
    """Validate parsed cases.json data against the schema and skill_dir."""
    _require(isinstance(data, dict), "cases.json: top level must be a JSON object")
    _check_keys(data, {"version", "cases"}, {"version", "cases"}, "cases.json")
    _require(type(data["version"]) is int and data["version"] == 1, "cases.json.version: must be integer 1")
    _require(isinstance(data["cases"], list) and bool(data["cases"]), "cases.json.cases: must be a non-empty list")

    seen_ids: set[str] = set()
    cases: list[dict[str, Any]] = []
    for idx, raw_case in enumerate(data["cases"]):
        p = f"cases[{idx}]"
        _require(isinstance(raw_case, dict), f"{p}: must be a JSON object")
        _check_keys(raw_case, {"id", "prompt", "files", "checks"}, {"id", "prompt", "checks"}, p)
        cid = raw_case["id"]
        _require(isinstance(cid, str) and bool(CASE_ID_RE.fullmatch(cid)), f"{p}.id: invalid case id {_q(cid)}")
        _require(cid not in seen_ids, f"{p}.id: duplicate case id {_q(cid)}")
        seen_ids.add(cid)
        _require(isinstance(raw_case["prompt"], str) and bool(raw_case["prompt"].strip()),
                 f"{p}.prompt: must be non-empty")
        raw_files = raw_case.get("files", [])
        _require(isinstance(raw_files, list), f"{p}.files: must be a list of paths")
        input_names: set[str] = set()
        for fidx, rel_path in enumerate(raw_files):
            resolve_contained_path(skill_dir, rel_path, f"{p}.files[{fidx}]", must_exist=True, expect_file=True)
            fname = rel_path.split("/")[-1]
            _require(fname.casefold() not in RESERVED_RUN_FILES,
                     f"{p}.files[{fidx}]: input name {_q(fname)} is reserved")
            _require(fname not in input_names, f"{p}.files[{fidx}]: input name {_q(fname)} duplicates another")
            input_names.add(fname)
        raw_checks = raw_case["checks"]
        _require(isinstance(raw_checks, list) and bool(raw_checks), f"{p}.checks: must be a non-empty list")
        checks = [_validate_check(c, skill_dir, f"{p}.checks[{i}]", input_names) for i, c in enumerate(raw_checks)]
        cases.append({"id": cid, "prompt": raw_case["prompt"], "files": list(raw_files), "checks": checks})
    return {"version": 1, "cases": cases}


def load_evals_file(skill_dir: Path, *, optional: bool = False) -> dict[str, Any] | None:
    """Load and validate <skill_dir>/evals/cases.json with symlink containment."""
    skill_root = _resolve_dir(skill_dir, "skill")
    if optional and not _present(skill_root / "evals", "evals"):
        return None
    evals_dir = resolve_contained_path(skill_root, "evals", "evals", must_exist=True)
    _require(evals_dir.is_dir(), "evals: expected a directory")
    if optional and not _present(evals_dir / "cases.json", EVALS_REL_PATH):
        return None
    cases_path = resolve_contained_path(skill_root, EVALS_REL_PATH, EVALS_REL_PATH, must_exist=True, expect_file=True)
    return validate_evals_data(load_strict_json(cases_path, EVALS_REL_PATH), skill_root)


def _json_equal(actual: Any, expected: Any) -> bool:
    stack = [(actual, expected)]
    while stack:
        a, b = stack.pop()
        if isinstance(a, bool) != isinstance(b, bool):
            return False
        if isinstance(a, dict) and isinstance(b, dict):
            if a.keys() != b.keys():
                return False
            stack.extend((a[k], b[k]) for k in a)
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                return False
            stack.extend(zip(a, b))
        elif a != b:
            return False
    return True

def _clean_script_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "LD_", "DYLD_"))}
    if "PATH" in env:
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if os.path.isabs(p)) or os.defpath
    return env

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
    safe_script = _q(raw_path)
    if not allow_scripts:
        raise ScriptExecutionDisabledError(f"script checks require --allow-scripts: {safe_script}")
    try:
        script = resolve_contained_path(skill_root, raw_path, "script", must_exist=True, expect_file=True)
    except EvalValidationError as exc:
        raise ScriptExecutionError(str(exc)) from exc
    if script.suffix != ".py" and not os.access(script, os.X_OK):
        raise ScriptExecutionError(f"script {safe_script} is not executable")

    # -E -s ignores PYTHON* and user site-packages while keeping sibling imports in script.parent.
    cmd = [sys.executable, "-E", "-s", str(script)] if script.suffix == ".py" else [str(script)]
    timed_out, rc, tail = False, 0, ""
    with tempfile.TemporaryFile(mode="w+b") as out_file:
        proc: subprocess.Popen[bytes] | None = None
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(run_dir.resolve()), env=_clean_script_env(), stdin=subprocess.DEVNULL,
                stdout=out_file, stderr=subprocess.STDOUT, shell=False, start_new_session=(os.name == "posix"),
            )
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        except OSError as exc:
            raise ScriptExecutionError(f"script {safe_script} could not start: {safe_text(str(exc))}") from exc
        finally:
            if proc is not None:
                _stop_process_group(proc)
        if not timed_out and rc != 0:
            out_file.flush()
            out_file.seek(max(0, out_file.tell() - OUTPUT_TAIL_BYTES))
            tail = out_file.read(OUTPUT_TAIL_BYTES).decode("utf-8", errors="replace").strip()
    if timed_out:
        return False, f"timed out after {timeout:g}s"
    if rc == 0:
        return True, "ok"
    detail = f": {_q(tail[-200:])}" if tail else ""
    if rc in (126, 127):
        raise ScriptExecutionError(f"script {safe_script} could not start (exit {rc}){detail}")
    return False, f"exit {rc}{detail}"


def _check_text(haystack: str, needle: str, want: bool) -> tuple[bool, str]:
    return (True, "ok") if (needle in haystack) == want else (
        False, f"{'missing' if want else 'contains'} {_q(needle)}"
    )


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
        return False, str(exc) if isinstance(exc, EvalValidationError) else safe_text(str(exc))
    for dot_path, expected in check["values"].items():
        cur: Any = parsed
        for seg in dot_path.split("."):
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            elif (
                isinstance(cur, list) and seg.isascii() and seg.isdigit()
                and len(seg) <= 7 and (idx := int(seg)) <= MAX_LIST_INDEX and idx < len(cur)
            ):
                cur = cur[idx]
            else:
                return False, f"{safe_text(dot_path)}: missing or invalid segment {_q(seg)}"
        if not _json_equal(cur, expected):
            exp_s, got_s = _q(expected), _q(cur)
            note = " (they differ after the part shown)" if exp_s == got_s else ""
            return False, f"{safe_text(dot_path, limit=100)}: expected {exp_s}, got {got_s}{note}"
    return True, "ok"


def _stratified_passes(strata: Sequence[tuple[int, int, int, int]]) -> dict[str, Any]:
    """Exact two-sided conditional pass test across cases (within-case margins fixed)."""
    dist, obs, expected = {0: 1}, 0, 0.0
    for bp, bt, cp, ct in strata:
        if bt <= 0 or ct <= 0:
            return {"verdict": "no difference shown", "p_value": 1.0}
        k = bp + cp
        obs, expected = obs + cp, expected + ct * k / (bt + ct)
        cw = {x: math.comb(ct, x) * math.comb(bt, k - x) for x in range(max(0, k - bt), min(ct, k) + 1)}
        nxt: dict[int, int] = {}
        for s, w1 in dist.items():
            for x, w2 in cw.items():
                nxt[s + x] = nxt.get(s + x, 0) + w1 * w2
        dist = nxt
    w_obs = dist[obs]
    p_val = min(1.0, sum(w for w in dist.values() if w <= w_obs) / sum(dist.values()))
    verdict = "no difference shown"
    if p_val <= ALPHA and not math.isclose(obs, expected, abs_tol=1e-12):
        verdict = "better" if obs > expected else "worse"
    return {"verdict": verdict, "p_value": p_val}


def fisher_exact_two_sided(b_pass: int, b_total: int, c_pass: int, c_total: int) -> float:
    """Exact two-sided Fisher test p-value using integer combinations."""
    return float(_stratified_passes([(b_pass, b_total, c_pass, c_total)])["p_value"])


def compare_passes(b_pass: int, b_total: int, c_pass: int, c_total: int) -> dict[str, Any]:
    """Single verdict rule for passes (>= 4 per side, two-sided Fisher p <= 0.05)."""
    if b_total < MIN_RUNS_PER_SIDE or c_total < MIN_RUNS_PER_SIDE:
        return {"verdict": NOT_ENOUGH_RUNS, "p_value": None}
    return _stratified_passes([(b_pass, b_total, c_pass, c_total)])


def compare_metric(
    base_vals: Sequence[float], cand_vals: Sequence[float], lower: str, higher: str
) -> dict[str, Any] | None:
    """Single verdict rule for numeric metrics: non-overlapping min..max ranges (>= 4 per side)."""
    if not base_vals and not cand_vals:
        return None
    b_rng = (min(base_vals), max(base_vals)) if base_vals else None
    c_rng = (min(cand_vals), max(cand_vals)) if cand_vals else None
    verdict = NOT_ENOUGH_RUNS if (len(base_vals) < MIN_RUNS_PER_SIDE or len(cand_vals) < MIN_RUNS_PER_SIDE) else (
        lower if c_rng is not None and b_rng is not None and c_rng[1] < b_rng[0] else
        higher if c_rng is not None and b_rng is not None and b_rng[1] < c_rng[0] else "no difference shown"
    )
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


def _missing_warnings(baseline: str, candidate: str, bm: int, cm: int, bi: int, ci: int) -> list[str]:
    b, c = safe_text(baseline), safe_text(candidate)
    tail = "may be caused by the skill — inspect or repeat them before trusting this verdict."
    if bm != cm:
        extra = f" (unfinished attempts: {b}: {bi}, {c}: {ci})" if bi != ci else ""
        return [f"missing run counts differ ({b}: {bm}, {c}: {cm}){extra}; missing runs {tail}"]
    if bi != ci:
        return [f"unfinished run counts differ ({b}: {bi}, {c}: {ci}); unfinished runs {tail}"]
    return []

def _summarize_side(runs: list[dict[str, Any]]) -> dict[str, Any]:
    comp, miss = [r for r in runs if r["complete"]], [r for r in runs if not r["complete"]]
    return {
        "expected": len(runs), "complete": len(comp), "missing": len(miss),
        "unfinished": sum(1 for r in miss if r["attempted"]), "passes": sum(1 for r in comp if r["passed"]),
        "tokens": [r["tokens"] for r in comp if r["tokens"] is not None],
        "seconds": [r["seconds"] for r in comp if r["seconds"] is not None],
        "versions": {r["version"] for r in comp if r["version"] is not None},
        "has_unversioned": any(r["version"] is None for r in comp),
        "missing_runs": [(r["id"], r["reason"]) for r in miss],
        "failed_runs": [(r["id"], r["failed"]) for r in comp if not r["passed"]],
    }

def _summarize_metric(cases: list[dict[str, Any]], key: str, lower: str, higher: str) -> str | None:
    if all(case["verdicts"][key] is None for case in cases):
        return None
    vs = [case["verdicts"][key]["verdict"] if case["verdicts"][key] is not None else NOT_ENOUGH_RUNS for case in cases]
    insuff = vs.count(NOT_ENOUGH_RUNS)
    summary = f"{lower} in {vs.count(lower)} of {len(cases)} cases, {higher} in {vs.count(higher) or 'none'}"
    return f"{summary} ({insuff} without enough runs)" if insuff else summary


def _score_one_run(
    side_case_dir: Path | None, results_root: Path, run_id: str, case: dict[str, Any],
    skill_root: Path, allow_scripts: bool, script_timeout: float,
) -> dict[str, Any]:
    attempted = False
    try:
        _require(side_case_dir is not None and _present(side_case_dir / run_id, "run folder"), "missing on this side")
        attempted = True
        rel_run = (side_case_dir / run_id).relative_to(results_root).as_posix()  # type: ignore[operator]
        run_dir = resolve_contained_path(results_root, rel_run, "run folder", must_exist=True)
        _require(run_dir.is_dir(), "run path is not a directory")
        _verify_run_dir_links(run_dir)
        _require(_present(run_dir / "meta.json", "meta.json"), "not marked complete (missing meta.json)")
        meta = load_strict_json(
            resolve_contained_path(run_dir, "meta.json", "meta.json", must_exist=True, expect_file=True), "meta.json"
        )
        _require(isinstance(meta, dict), "invalid meta.json (must be a JSON object)")
        if meta.get("status") != "ok":
            detail = "missing status" if "status" not in meta else f"status={_q(meta['status'])}"
            raise ValueError(f"not marked complete ({detail})")
        tokens, seconds, version = meta.get("tokens"), meta.get("seconds"), meta.get("version")
        ok_tok = tokens is None or (type(tokens) is int and 0 <= tokens <= MAX_TOKENS)
        ok_sec = seconds is None or (
            type(seconds) in (int, float) and math.isfinite(seconds) and 0 <= seconds <= MAX_SECONDS
        )
        _require(ok_tok, "invalid meta.json (tokens must be a non-negative integer within range)")
        _require(ok_sec, "invalid meta.json (seconds must be a non-negative finite number within range)")
        _require(version is None or (isinstance(version, str) and bool(version.strip())),
                 "invalid meta.json (version must be a non-empty string)")
        _require(_present(run_dir / "answer.md", "answer.md"), "missing answer.md")
        ans = resolve_contained_path(run_dir, "answer.md", "answer.md", must_exist=True, expect_file=True)
        answer_text = ans.read_text(encoding="utf-8")
        _require(bool(answer_text.strip()), "empty answer.md")
    except (ValueError, OSError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, EvalValidationError) else safe_text(str(exc))
        return {"id": run_id, "complete": False, "attempted": attempted, "reason": reason}

    failed: list[tuple[str, str]] = []
    for chk in case["checks"]:
        ok, reason = evaluate_check(
            chk, skill_root, run_dir, answer_text, allow_scripts=allow_scripts, script_timeout=script_timeout
        )
        if not ok:
            failed.append((f"{chk['type']}({_q(chk['path'] if 'path' in chk else chk['text'])})", reason))
    return {
        "id": run_id, "complete": True, "attempted": True, "passed": not failed, "failed": failed,
        "tokens": tokens, "seconds": float(seconds) if seconds is not None else None, "version": version,
    }


def _score_case(
    case: dict[str, Any], side_dirs: dict[str, Path], results_root: Path, skill_root: Path,
    baseline: str, candidate: str, allow_scripts: bool, script_timeout: float,
) -> dict[str, Any]:
    cid, case_dirs, run_id_set = case["id"], {baseline: None, candidate: None}, set()
    for side in (baseline, candidate):
        if _present(side_dirs[side] / cid, f"{side}/{cid}"):
            cdir = resolve_contained_path(results_root, f"{side}/{cid}", f"{side}/{cid}", must_exist=True)
            _require(cdir.is_dir(), f"{safe_text(side)}/{cid}: expected a directory")
            case_dirs[side] = cdir
            run_id_set.update(_child_dirs(cdir, f"{side}/{cid}"))
    run_ids = sorted(run_id_set)
    b, c = [
        _summarize_side([
            _score_one_run(case_dirs[s], results_root, rid, case, skill_root, allow_scripts, script_timeout)
            for rid in run_ids
        ])
        for s in (baseline, candidate)
    ]
    verdicts = compare_sides(
        b["passes"], b["complete"], c["passes"], c["complete"], b["tokens"], c["tokens"], b["seconds"], c["seconds"]
    )
    warns = _missing_warnings(baseline, candidate, b["missing"], c["missing"], b["unfinished"], c["unfinished"])
    return {"id": cid, "baseline": b, "candidate": c, "verdicts": verdicts, "warnings": warns}


def _build_overall(
    case_reports: list[dict[str, Any]], baseline: str, candidate: str, unknown_cases: list[str]
) -> dict[str, Any]:
    eligible = [
        c for c in case_reports if min(c["baseline"]["complete"], c["candidate"]["complete"]) >= MIN_RUNS_PER_SIDE
    ]
    strata = [
        (c["baseline"]["passes"], c["baseline"]["complete"], c["candidate"]["passes"], c["candidate"]["complete"])
        for c in eligible
    ]
    pb, nb, pc, nc = (sum(col) for col in zip(*strata)) if strata else (0, 0, 0, 0)
    ov_passes = _stratified_passes(strata) if eligible else {"verdict": NOT_ENOUGH_RUNS, "p_value": None}
    improved = [c["id"] for c, (bp, bt, cp, ct) in zip(eligible, strata) if cp * bt > bp * ct]
    regressed = [c["id"] for c, (bp, bt, cp, ct) in zip(eligible, strata) if cp * bt < bp * ct]
    warnings: list[str] = []
    if unknown_cases:
        unk = _safe_join(unknown_cases, quoted=False)
        warnings.append(f"ignored unknown case folder(s) not in {EVALS_REL_PATH}: {unk}.")
    if unequal := [c["id"] for c, (_, bt, _, ct) in zip(eligible, strata) if bt != ct]:
        warnings.append(
            f"complete run counts differ between sides on {_safe_join(unequal, quoted=False)}; "
            "overall compares within cases."
        )
    bs, cs = [c["baseline"] for c in case_reports], [c["candidate"] for c in case_reports]
    tot_bm, tot_cm = sum(x["missing"] for x in bs), sum(x["missing"] for x in cs)
    tot_bi, tot_ci = sum(x["unfinished"] for x in bs), sum(x["unfinished"] for x in cs)
    warnings.extend(_missing_warnings(baseline, candidate, tot_bm, tot_cm, tot_bi, tot_ci))
    if ov_passes["verdict"] in ("better", "worse"):
        same_dir, opp_dir = (improved, regressed) if ov_passes["verdict"] == "better" else (regressed, improved)
        if len(case_reports) > 1 and len(same_dir) == 1:
            warnings.append(f"overall passes verdict is driven by only one case ({same_dir[0]}).")
        if opp_dir:
            warnings.append(f"case(s) moved in the opposite direction: {_safe_join(opp_dir, quoted=False)}.")
    elif improved and regressed:
        warnings.append(
            f"cases moved in opposite directions (higher: {_safe_join(improved, quoted=False)}; "
            f"lower: {_safe_join(regressed, quoted=False)})."
        )
    return {
        "expected": sum(x["expected"] for x in bs), "eligible_cases": len(eligible),
        "baseline_complete": sum(x["complete"] for x in bs), "baseline_missing": tot_bm,
        "candidate_complete": sum(x["complete"] for x in cs), "candidate_missing": tot_cm,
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
    skill_root = _resolve_dir(skill_dir, "skill")
    cases_cfg = (load_evals_file(skill_root) or {})["cases"]
    scripts = sorted({chk["path"] for case in cases_cfg for chk in case["checks"] if chk["type"] == "script"})
    if scripts and not allow_scripts:
        raise ScriptExecutionDisabledError(
            f"case file defines script checks (pass --allow-scripts to run them): {_safe_join(scripts, quoted=True)}"
        )
    sides = (("baseline", baseline), ("candidate", candidate))
    _require(baseline != candidate and all(len(validate_relative_path(v, k)) == 1 for k, v in sides),
             "baseline and candidate must be distinct single folder names")
    results_root = _resolve_dir(results_dir, "results")
    _child_dirs(results_root, "results")
    side_dirs = {s: resolve_contained_path(results_root, s, f"results.{safe_text(s)}", must_exist=True)
                 for s in (baseline, candidate)}
    _require(all(d.is_dir() for d in side_dirs.values()), "results: baseline and candidate must be directories")
    known_ids = {case["id"] for case in cases_cfg}
    unknown_cases = sorted({n for s, d in side_dirs.items() for n in _child_dirs(d, s) if n not in known_ids})
    case_reports = [
        _score_case(c, side_dirs, results_root, skill_root, baseline, candidate, allow_scripts, script_timeout)
        for c in cases_cfg
    ]
    for side_key, side_name in (("baseline", baseline), ("candidate", candidate)):
        versions = set().union(*(c[side_key]["versions"] for c in case_reports))
        mixed = len(versions) > 1 or (versions and any(c[side_key]["has_unversioned"] for c in case_reports))
        _require(not mixed, f"{safe_text(side_name)}: mixes runs from different versions "
                            f"({_safe_join(sorted(versions))}); use a new results folder per version")
    return {"skill": skill_root.name, "baseline": baseline, "candidate": candidate,
            "cases": case_reports, "overall": _build_overall(case_reports, baseline, candidate, unknown_cases)}


def _fmt_runs(base: str, cand: str, bc: int, bm: int, cc: int, cm: int, expected: int) -> str:
    return "  Runs: no runs found" if expected == 0 else (
        f"  Runs: {base} {bc} complete, {bm} missing (of {expected}); "
        f"{cand} {cc} complete, {cm} missing (of {expected})"
    )

def _fmt_passes(p_res: dict[str, Any]) -> str:
    return f"{p_res['verdict']} (p={p_res['p_value']:.4f})" if p_res["p_value"] is not None else str(p_res["verdict"])

def _fmt_range(rng: tuple[float, float] | None, count: int, is_float: bool) -> str:
    return "none" if rng is None else (
        f"{rng[0]:.2f}..{rng[1]:.2f} (n={count})" if is_float else f"{int(rng[0])}..{int(rng[1])} (n={count})"
    )


def format_report(report: dict[str, Any]) -> str:
    """Render a plain-text evaluation report from score_results()."""
    base, cand = safe_text(report["baseline"]), safe_text(report["candidate"])
    lines = [
        f"Skill: {safe_text(report['skill'])}", f"Sides: {base} (baseline) vs {cand} (candidate)",
        (f"Rule: >= {MIN_RUNS_PER_SIDE} complete runs per side; passes use two-sided Fisher exact test "
         f"(p <= {ALPHA}, stratified within cases overall); tokens/seconds use non-overlapping min..max ranges."),
    ]
    for case in report["cases"]:
        b, c, v = case["baseline"], case["candidate"], case["verdicts"]
        lines.extend([
            "", f"Case: {safe_text(case['id'])}",
            _fmt_runs(base, cand, b["complete"], b["missing"], c["complete"], c["missing"], b["expected"]),
            f"  Passes: {b['passes']}/{b['complete']} vs {c['passes']}/{c['complete']} -> {_fmt_passes(v['passes'])}",
        ])
        for label, key, flt in (("Tokens", "tokens", False), ("Seconds", "seconds", True)):
            if (m := v[key]) is not None:
                lines.append(f"  {label}: {_fmt_range(m['baseline_range'], m['baseline_n'], flt)} vs "
                             f"{_fmt_range(m['candidate_range'], m['candidate_n'], flt)} -> {m['verdict']}")
        for sname, ssum in ((base, b), (cand, c)):
            if ssum["missing_runs"]:
                lines.append(f"  Missing ({sname}): " + ", ".join(
                    f"{safe_text(r)} ({safe_text(m)})" for r, m in ssum["missing_runs"]))
            for rid, fails in ssum["failed_runs"]:
                parts = "; ".join(f"{safe_text(l)}: {safe_text(r, limit=SAFE_REPR_LIMIT * 3)}" for l, r in fails)
                lines.append(f"  Failed ({sname}/{safe_text(rid)}): {parts}")
        lines.extend(f"  Warning: {safe_text(w, limit=SAFE_REPR_LIMIT * 2)}" for w in case["warnings"])

    ov, ov_v = report["overall"], report["overall"]["passes"]["verdict"]
    no_single = (f"; no single case reached {ov_v}" if ov_v in ("better", "worse") and
                 not any(c["verdicts"]["passes"]["verdict"] == ov_v for c in report["cases"]) else "")
    within = f"(compared within {ov['eligible_cases']} of {len(report['cases'])} cases{no_single})"
    lines.extend([
        "", "Overall",
        _fmt_runs(base, cand, ov["baseline_complete"], ov["baseline_missing"],
                  ov["candidate_complete"], ov["candidate_missing"], ov["expected"]),
        (f"  Passes: {ov['pooled_baseline_passes']}/{ov['pooled_baseline_complete']} vs "
         f"{ov['pooled_candidate_passes']}/{ov['pooled_candidate_complete']} -> {_fmt_passes(ov['passes'])} {within}"),
        f"  Passes by case: {ov['passes_by_case']}",
        *(f"  {lbl}: {ov[k]}" for lbl, k in (("Tokens", "tokens"), ("Seconds", "seconds")) if ov[k] is not None),
    ])
    if ov["left_out"]:
        lo = _safe_join(ov["left_out"], quoted=False)
        lines.append(f"  Left out of overall passes (< {MIN_RUNS_PER_SIDE} complete runs on a side): {lo}")
    lines.extend(f"  Warning: {safe_text(w, limit=SAFE_REPR_LIMIT * 3)}" for w in ov["warnings"])
    lines.append(f"  Note: {ov['note']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    configure_safe_streams()
    p = argparse.ArgumentParser(description="Score saved baseline vs candidate skill evaluation runs.")
    for arg in ("skill_dir", "results_dir"):
        p.add_argument(arg, type=Path)
    p.add_argument("--baseline", default=DEFAULT_BASELINE)
    p.add_argument("--candidate", default=DEFAULT_CANDIDATE)
    p.add_argument("--allow-scripts", action="store_true", help="Run check scripts listed in evals/cases.json")
    p.add_argument("--script-timeout", type=float, default=10.0)
    args = p.parse_args(argv)
    try:
        _require(math.isfinite(args.script_timeout) and args.script_timeout > 0,
                 "--script-timeout must be a positive finite number")
        report = score_results(args.skill_dir, args.results_dir, baseline=args.baseline, candidate=args.candidate,
                               allow_scripts=args.allow_scripts, script_timeout=args.script_timeout)
    except (EvalValidationError, ScriptExecutionDisabledError, ScriptExecutionError) as exc:
        print(f"Error: {safe_text(str(exc), limit=SAFE_REPR_LIMIT * 2)}", file=sys.stderr)
        return 2
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
