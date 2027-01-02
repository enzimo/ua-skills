#!/usr/bin/env python3
"""Run ledger for a coder-critic team.

The team lead is the only writer. It records each worker turn, asks whose turn
comes next, prints the brief for that turn, and computes the statistics the
work report shows. Standard library only; Python 3.9 or newer.

    cct.py init  RUN_DIR --brief BRIEF.json
    cct.py post  RUN_DIR --actor coder|critic|lead --file TURN.json
    cct.py state RUN_DIR [--json]
    cct.py turn  RUN_DIR --for coder|critic [--full]
    cct.py show  RUN_DIR (--item C03 | --event 12 | --items)
    cct.py verify RUN_DIR [--only A1 A2] [--timeout SECONDS]
    cct.py stats RUN_DIR [--out stats.json]
    cct.py tidy  RUN_DIR --merged [--worktree]
    cct.py experiment DIR [DIR ...]
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:  # POSIX lock; the lead is the only writer, the lock guards accidents.
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX hosts
    fcntl = None

SCHEMA = 2
SKILL_DIR = Path(__file__).resolve().parent.parent
LEDGER = "ledger.jsonl"
ROLE_FILES = ("protocol.md", "coder.md", "critic.md")
REPORT_FILES = ("stats.json", "report.html", "report-t3.html")

CORE_LENSES = [
    "intent", "correctness", "security", "scalability", "modularity",
    "complexity", "concurrency", "failure_handling", "testing",
]
EXTRA_LENSES = ["data_integrity", "compatibility", "operability"]
# A miss here costs the most and a probe often cannot settle it, so a blocking
# critique may still be only "possible" at a checkpoint.
PROTECTED_LENSES = ["security", "concurrency", "data_integrity", "compatibility"]
LENS_LABELS = {
    "intent": "Intent", "correctness": "Correctness", "security": "Security",
    "scalability": "Scalability", "modularity": "Modularity",
    "complexity": "Unnecessary complexity", "concurrency": "Concurrency",
    "failure_handling": "Failure handling", "testing": "Testing",
    "data_integrity": "Data integrity", "compatibility": "Compatibility",
    "operability": "Operability",
}
SEVERITIES = ["blocking", "should_fix", "consider"]
CONFIDENCE = ["verified", "likely", "possible"]
DECISIONS = ["accept", "partial", "reject"]
POSITIONS = ["withdraw", "maintain", "amend"]
REVIEW_VERDICTS = ["approve", "approve_with_changes", "needs_rework", "goal_unclear"]
REVIEW_STAGES = ["after_pr", "before_run"]
FINDING_STATUS = ["open", "fixed", "issue_filed", "proposed", "accepted_risk", "wont_fix"]
CRITERION_STATUS = ["met", "partial", "unmet", "unverified"]
CRITERION_LAYERS = ["deterministic", "semantic"]
LAYER_ALIASES = {"l1": "deterministic", "deterministic": "deterministic",
                 "l2": "semantic", "semantic": "semantic"}
OUTCOMES = ["ready_to_merge", "needs_attention", "blocked", "abandoned"]
INTERVENTION_REASONS = [
    "blocker_dispute", "loop", "stall", "scope_drift", "tests_failing",
    "worker_replaced", "clarification", "budget", "other",
]
LIMIT_KEYS = ["max_checkpoints", "stall_minutes", "fix_rounds"]
ACTOR_OF = {
    "plan": "coder", "response": "coder", "final_call": "coder",
    "checkpoint": "coder", "pr": "coder",
    "review": "critic", "rebuttal": "critic",
    "brief": "lead", "intervention": "lead", "note": "lead", "limits": "lead",
    "review_result": "lead", "fix_request": "lead", "finding_update": "lead",
    "acceptance": "lead", "narrative": "lead", "close": "lead", "verify": "lead",
}
# Competing plans are a trial: this share of the runs that open a new pull
# request gets a second plan, and 'experiment' says whether it was worth it.
PLAN_DRAW_PERCENT = 10
GAIN_KINDS = ["defect", "improvement"]
# Set before the first drawn run, so the results cannot choose the rule.
TRIAL_MIN_RUNS, TRIAL_MAX_RUNS = 10, 20
TRIAL_KEEP_SHARE, TRIAL_STOP_SHARE = 0.3, 0.1
VERIFY_TIMEOUT = 1800  # seconds one acceptance check may run
OUTPUT_TAIL = 1500  # characters of a check's output kept in the ledger
# Lead turns that may come at any point; check_turn adds the conditions.
LEAD_ANYTIME = {"intervention", "note", "limits", "narrative", "acceptance", "close",
                "finding_update", "review_result", "fix_request"}
DONE = {"accepted", "partial", "rejected", "withdrawn"}
REOPENABLE = {"rejected", "partial", "withdrawn"}


class CctError(Exception):
    """A turn or command that the protocol refuses; the message says why."""


# --------------------------------------------------------------------- utils

def now_iso(at: Optional[str] = None) -> str:
    if at is not None:
        try:
            parsed = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise CctError(f"invalid timestamp '{at}': expected ISO 8601") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def minutes_between(a: str, b: str) -> float:
    parse = lambda ts: dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))  # noqa: E731
    return round((parse(b) - parse(a)).total_seconds() / 60.0, 1)


def git(repo: str, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, check=False
    )
    if check and proc.returncode != 0:
        raise CctError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def numstat(repo: str, rev_range: str) -> List[Dict[str, Any]]:
    files = []
    for line in git(repo, "diff", "--numstat", "-M", rev_range).splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        adds, dels, path = parts[0], parts[1], parts[-1]
        binary = adds == "-"
        files.append({"path": path, "adds": 0 if binary else int(adds),
                      "dels": 0 if binary else int(dels), "binary": binary,
                      "kind": file_kind(path)})
    return files


TEST_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)test_[^/]+$|_test\.[^/]+$|"
    r"\.(test|spec)\.[^/]+$|Tests?\.[^/]+$"
)
DOC_RE = re.compile(r"(^|/)docs?/|\.(md|rst|adoc|txt)$|(^|/)(README|CHANGELOG|LICENSE)[^/]*$",
                    re.IGNORECASE)


def file_kind(path: str) -> str:
    if TEST_RE.search(path):
        return "tests"
    if DOC_RE.search(path):
        return "docs"
    return "source"


def worktree_problem(repo: str) -> str:
    """Why the checkout cannot be reviewed as commits, or an empty string."""
    changed = git(repo, "status", "--porcelain", "--untracked-files=no")
    if changed:
        return "commit every change first; the critic reviews commits"
    untracked = git(repo, "ls-files", "--others", "--exclude-standard").splitlines()
    if untracked:
        names = ", ".join(untracked[:5]) + (" …" if len(untracked) > 5 else "")
        return (f"untracked files are not in any commit ({names}); add them, or ignore "
                "them in .gitignore or .git/info/exclude")
    return ""


def read_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CctError(f"cannot read {path}: {exc.strerror or exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CctError(f"{path} is not valid JSON: {exc}") from exc


def need(obj: Dict[str, Any], key: str, where: str, kind: type = str) -> Any:
    if not isinstance(obj, dict):
        raise CctError(f"{where}: expected a JSON object")
    value = obj.get(key)
    if value is None or (kind is str and isinstance(value, str) and not value.strip()):
        raise CctError(f"{where}: '{key}' is required")
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise CctError(f"{where}: '{key}' must be a {kind.__name__}")
    return value


def text_of(obj: Dict[str, Any], key: str, where: str) -> str:
    value = obj.get(key, "")
    if not isinstance(value, str):
        raise CctError(f"{where}: '{key}' must be a string")
    return value


def list_of(obj: Dict[str, Any], key: str, where: str, of: type,
            required: bool = True, nonempty: bool = False) -> List[Any]:
    value = obj.get(key)
    if value is None and not required:
        return []
    if not isinstance(value, list):
        raise CctError(f"{where}: '{key}' must be a list")
    if nonempty and not value:
        raise CctError(f"{where}: '{key}' must not be empty")
    for n, element in enumerate(value, 1):
        if not isinstance(element, of) or (of is str and not element.strip()):
            kind = "non-empty string" if of is str else "JSON object"
            raise CctError(f"{where}: entry {n} of '{key}' must be a {kind}")
    return value


def one_of(value: Any, allowed: List[str], where: str) -> str:
    if value not in allowed:
        raise CctError(f"{where}: '{value}' is not one of {', '.join(allowed)}")
    return value


def validate_limits(limits: Any, where: str, nonempty: bool = False) -> Dict[str, Any]:
    if not isinstance(limits, dict):
        raise CctError(f"{where}: 'limits' must be a JSON object")
    if nonempty and not limits:
        raise CctError(f"{where}: give at least one limit")
    for key, value in limits.items():
        one_of(key, LIMIT_KEYS, f"{where} key")
        if (not isinstance(value, (int, float)) or isinstance(value, bool)
                or not math.isfinite(value) or value <= 0):
            raise CctError(f"{where}: {key} must be a positive number")
    return limits


def id_order(value: str) -> Tuple[str, int]:
    """Sort C2 before C10 and F2 before F10."""
    match = re.match(r"([A-Za-z]*)(\d+)", value)
    return (match.group(1), int(match.group(2))) if match else (value, 0)


def web_link(obj: Dict[str, Any], key: str, where: str) -> str:
    value = need(obj, key, where).strip()
    if not re.match(r"https?://\S+$", value):
        raise CctError(f"{where}: '{key}' must be an http(s) link")
    return value


def span(ids: List[str]) -> str:
    if not ids:
        return "none"
    if len(ids) <= 3:
        return ", ".join(ids)
    return f"{ids[0]}–{ids[-1]} ({len(ids)})"


def round_label(key: str) -> str:
    if key == "plan":
        return "Plan"
    if key.startswith("final"):
        return "Final review" + (f" {key.split('-')[1]}" if "-" in key else "")
    if key.startswith("cp"):
        return f"Checkpoint {key[2:]}"
    if key.startswith("fix"):
        base, _, again = key[3:].partition("-")
        return f"Fix round {base}" + (f" ({again})" if again else "")
    return key


def past(decision: str) -> str:
    return {"accept": "accepted", "partial": "partial", "reject": "rejected"}[decision]


# -------------------------------------------------------------------- ledger

class Run:
    """The ledger of one run and the state derived from it."""

    def __init__(self, run_dir: Path):
        self.dir = run_dir.resolve()
        self.path = self.dir / LEDGER
        self.dry = False  # set on trial copies: validate without side effects
        if not self.path.exists():
            raise CctError(f"{self.dir} has no {LEDGER}; run 'cct.py init' first")
        self.events: List[Dict[str, Any]] = []
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise CctError(f"{self.path}:{n} is corrupt: {exc}") from exc
                if not isinstance(event, dict) or "type" not in event or "data" not in event:
                    raise CctError(f"{self.path}:{n} is corrupt: expected a ledger event object")
                self.events.append(event)
        if not self.events or self.events[0]["type"] != "brief":
            raise CctError(f"{self.path} does not start with a brief")
        self.brief = self.events[0]["data"]
        self.replay()

    # The state is rebuilt from scratch on every load, so it never drifts from
    # the ledger.
    def replay(self) -> None:
        self.items: Dict[str, Dict[str, Any]] = {}
        self.findings: Dict[str, Dict[str, Any]] = {}
        self.rounds: List[Dict[str, Any]] = []
        self.checkpoints: List[Dict[str, Any]] = []
        self.limits: Dict[str, Any] = dict(self.brief.get("limits") or {})
        self.fix_rounds = 0
        self.in_fix = False
        self.fix_note = ""  # the lead's note on the current fix round, shown in its briefs
        self.pr: Optional[Dict[str, Any]] = None
        self.reviews: List[Dict[str, Any]] = []
        self.acceptance: Optional[Dict[str, Any]] = None
        self.acceptance_seq = 0
        self.tests_waived = False  # the lead said this change has nothing to test
        self.verified_at: Dict[str, str] = {}  # criterion -> commit 'verify' last ran it at
        self.narrative: Optional[Dict[str, Any]] = None
        self.closed: Optional[Dict[str, Any]] = None
        self.interventions: List[Dict[str, Any]] = []
        self.pending_review: Optional[str] = None  # round awaiting the critic
        self.criteria_history: Dict[str, List[Dict[str, Any]]] = {
            c["id"]: [] for c in self.brief.get("acceptance_criteria", [])
        }
        for event in self.events[1:]:
            self.apply(event)

    def round_named(self, key: str) -> Dict[str, Any]:
        for rnd in self.rounds:
            if rnd["key"] == key:
                return rnd
        rnd = {"key": key, "events": [], "items": []}
        self.rounds.append(rnd)
        return rnd

    def apply(self, event: Dict[str, Any]) -> None:
        kind, data, rkey = event["type"], event["data"], event.get("round")
        if rkey:
            self.round_named(rkey)["events"].append(event["seq"])
        if kind == "plan":
            self.pending_review = "plan"
        elif kind == "checkpoint":
            self.checkpoints.append(event)
            self.pending_review = rkey
            for fid in data.get("addresses", []):
                self.findings[fid].setdefault("addressed_in", []).append(rkey)
            self._record_criteria_checks(event)
        elif kind == "review":
            self.pending_review = None
            for item in data["items"]:
                self.items[item["id"]] = {**item, "round": rkey, "raised_seq": event["seq"],
                                          "state": "awaiting_decision", "history": []}
                self.round_named(rkey)["items"].append(item["id"])
            self._record_criteria_checks(event)
        elif kind == "response":
            for dec in data["decisions"]:
                item = self.items[dec["item"]]
                item["history"].append({"by": "coder", "kind": kind, **dec})
                item["decision"] = dec["decision"]
                item["rationale"] = dec.get("rationale", "")
                item["decided_by"] = "coder"
                item["state"] = ("awaiting_rebuttal" if self.rebuttal_eligible(item, dec["decision"])
                                 else past(dec["decision"]))
        elif kind == "final_call":
            for dec in data["decisions"]:
                item = self.items[dec["item"]]
                item["history"].append({"by": "coder", "kind": kind, **dec})
                item["decision"] = dec["decision"]
                item["final_rationale"] = dec.get("rationale", "")
                item["decided_by"] = "coder"
                item["state"] = past(dec["decision"])
        elif kind == "rebuttal":
            for pos in data["positions"]:
                item = self.items[pos["item"]]
                item["history"].append({"by": "critic", "kind": "rebuttal", **pos})
                item["rebuttal"] = pos
                if pos["position"] == "withdraw":
                    item["state"] = "withdrawn"
                elif item["severity"] == "blocking":
                    item["state"] = "awaiting_ruling"
                else:
                    item["state"] = "awaiting_final_call"
        elif kind == "intervention":
            self.interventions.append(event)
            if "waive_tests" in data:
                self.tests_waived = data["waive_tests"]
            for rule in data.get("rulings", []):
                item = self.items[rule["item"]]
                item["history"].append({"by": "lead", "kind": "ruling", **rule})
                item["decision"] = rule["decision"]
                item["ruling"] = rule
                item["decided_by"] = "lead"
                item["state"] = past(rule["decision"])
        elif kind == "limits":
            self.limits.update(data["limits"])
        elif kind == "pr":
            if data.get("update"):
                self.pr = {**(self.pr or {}), "head_sha": data["head_sha"], "updated_seq": event["seq"]}
            else:
                self.pr = {**data, "seq": event["seq"]}
        elif kind == "review_result":
            stage = data.get("stage", "after_pr")
            self.reviews.append({**data, "stage": stage, "seq": event["seq"]})
            for finding in data.get("findings", []):
                self.findings[finding["id"]] = {**finding, "status": "open", "stage": stage}
        elif kind == "fix_request":
            self.fix_rounds += 1
            self.in_fix = True
            self.fix_note = data.get("note", "")
            for fid in data["findings"]:
                self.findings[fid]["fix_round"] = self.fix_rounds
                self.findings[fid].pop("rechecked", None)
        elif kind == "finding_update":
            fix_cps = self.fix_checkpoints() if self.in_fix else []
            can_recheck = (not fix_cps) or (
                not self.pending_review
                and (self.pr or {}).get("updated_seq", 0) >= fix_cps[-1]["seq"]
            )
            for upd in data["updates"]:
                finding = self.findings[upd["finding"]]
                # Each update replaces the last one's reason, so no stale note
                # or evidence stays next to a new status.
                for key in ("note", "evidence", "issue_url"):
                    finding.pop(key, None)
                finding.update({k: v for k, v in upd.items() if k != "finding"})
                finding["update_seq"] = event["seq"]
                if self.in_fix and can_recheck and finding.get("fix_round") == self.fix_rounds:
                    finding["rechecked"] = True
            if self.in_fix and not self.unchecked_fix_findings():
                self.in_fix = False
        elif kind == "acceptance":
            self.acceptance = data
            self.acceptance_seq = event["seq"]
        elif kind == "verify":
            self._record_criteria_checks(event)
            for chk in data["criteria_checks"]:
                self.verified_at[chk["id"]] = data["head"]
        elif kind == "narrative":
            self.narrative = data
        elif kind == "close":
            self.closed = data

    def _record_criteria_checks(self, event: Dict[str, Any]) -> None:
        for chk in event["data"].get("criteria_checks") or []:
            self.criteria_history.setdefault(chk["id"], []).append({
                "seq": event["seq"], "actor": event["actor"], "round": event.get("round"),
                "passed": chk["passed"], "evidence": chk["evidence"],
            })

    def criteria_regret(self, pending: Sequence[Dict[str, Any]] = ()) -> Dict[str, Any]:
        """Paired directional regret (GUARD): Regressed > Unsolved Gap > Mastered (pinned).

        `pending` holds the criteria checks of a turn that is not recorded yet.
        """
        regressed: List[Dict[str, Any]] = []
        unsolved: List[Dict[str, Any]] = []
        mastered: List[Dict[str, Any]] = []
        unchecked: List[Dict[str, Any]] = []
        layer1_failed: List[str] = []
        for c in self.brief.get("acceptance_criteria", []):
            cid = c["id"]
            hist = (self.criteria_history.get(cid) or []) + [c for c in pending if c["id"] == cid]
            base = {"id": cid, "text": c["text"]}
            if c.get("layer"):
                base["layer"] = c["layer"]
            if c.get("check"):
                base["check"] = c["check"]
            if not hist:
                unchecked.append(base)
                continue
            curr = hist[-1]
            last_pass = next((h for h in reversed(hist[:-1]) if h["passed"]), None)
            entry = {**base, "passed": curr["passed"], "evidence": curr["evidence"],
                     "seq": curr.get("seq"),
                     "round": curr.get("round"), "actor": curr.get("actor")}
            if not curr["passed"] and c.get("layer") == "deterministic":
                layer1_failed.append(cid)
            if not curr["passed"] and last_pass is not None:
                regressed.append({**entry, "priority": 2, "prev_round": last_pass.get("round")})
            elif not curr["passed"]:
                unsolved.append({**entry, "priority": 1})
            else:
                mastered.append({**entry, "priority": 0})
        return {
            "has_checks": any(bool(h) for h in self.criteria_history.values()),
            "regressed": regressed,
            "unsolved_gaps": unsolved,
            "mastered": mastered,
            "unchecked": unchecked,
            "layer1_failed": layer1_failed,
        }

    def not_verified(self) -> List[str]:
        """Criteria with a check command that 'cct.py verify' has not run at the last checkpoint."""
        head = self.reviewed_head()
        return [c["id"] for c in self.brief.get("acceptance_criteria", [])
                if c.get("check") and self.verified_at.get(c["id"]) != head]

    def rebuttal_eligible(self, item: Dict[str, Any], decision: str) -> bool:
        if decision == "accept":
            return False
        return item["round"] == "plan" or item["severity"] == "blocking"

    def items_where(self, pred) -> List[str]:
        return [iid for iid, item in self.items.items() if pred(item)]

    def unchecked_fix_findings(self) -> List[str]:
        return [fid for fid, f in self.findings.items()
                if f.get("fix_round") == self.fix_rounds and not f.get("rechecked")]

    def fix_checkpoints(self) -> List[Dict[str, Any]]:
        if not self.fix_rounds:
            return []
        base = f"fix{self.fix_rounds}"
        return [c for c in self.checkpoints
                if c["round"] == base or c["round"].startswith(base + "-")]

    def limit(self, key: str, default: Any) -> Any:
        value = self.limits.get(key)
        return default if value is None else value

    def checkpoint_round(self, final: bool) -> str:
        """The round name the next checkpoint gets."""
        if self.in_fix:
            base = f"fix{self.fix_rounds}"
        elif final or self.final_checkpoints():
            base = "final"
        else:
            return f"cp{sum(1 for c in self.checkpoints if c['round'].startswith('cp')) + 1}"
        k = sum(1 for c in self.checkpoints if c["round"] == base or c["round"].startswith(base + "-"))
        return base if k == 0 else f"{base}-{k + 1}"

    def final_checkpoints(self) -> List[Dict[str, Any]]:
        return [c for c in self.checkpoints if c["round"].startswith("final")]

    def last_review_items(self) -> List[str]:
        reviews = [e for e in self.events if e["type"] == "review"]
        return [i["id"] for i in reviews[-1]["data"]["items"]] if reviews else []

    def reviewed_head(self) -> Optional[str]:
        return self.checkpoints[-1]["data"]["git"]["head"] if self.checkpoints else None

    def blocking_open(self) -> List[str]:
        return [fid for fid, f in self.findings.items()
                if f["severity"] == "blocking" and f["status"] == "open"]

    def review_at(self, stage: str) -> Optional[Dict[str, Any]]:
        return next((r for r in self.reviews if r["stage"] == stage), None)

    def review_ran(self) -> bool:
        return any(r.get("ran") for r in self.reviews)

    def not_rechecked(self) -> List[str]:
        """Findings of a review from before the run that nobody checked at the pull request's head."""
        if not self.pr:
            return []
        return [fid for fid, f in self.findings.items()
                if f.get("stage") == "before_run" and f.get("update_seq", 0) < self.pr["seq"]]

    def undecided(self) -> List[str]:
        """Open findings with no recorded reason: nobody has said what happens to them."""
        return [fid for fid, f in self.findings.items()
                if f["status"] == "open" and not f.get("note")]

    # Whose move is it? Every entry is a valid next turn; open critiques first.
    def expectations(self) -> List[Dict[str, Any]]:
        if self.closed:
            return []
        exp: List[Dict[str, Any]] = []
        for state, actor, kind in (("awaiting_decision", "coder", "response"),
                                   ("awaiting_rebuttal", "critic", "rebuttal"),
                                   ("awaiting_final_call", "coder", "final_call"),
                                   ("awaiting_ruling", "lead", "intervention")):
            ids = self.items_where(lambda i, s=state: i["state"] == s)
            if ids:
                exp.append({"actor": actor, "type": kind, "items": ids})
        if exp:
            if exp[-1]["type"] == "intervention":
                exp[-1]["why"] = "a blocking critique the critic kept needs your ruling"
            return exp
        if self.pending_review:
            return [{"actor": "critic", "type": "review", "round": self.pending_review}]
        if not any(e["type"] == "plan" for e in self.events):
            return [{"actor": "coder", "type": "plan"}]
        if self.in_fix:
            base = f"fix{self.fix_rounds}"
            fix_cps = self.fix_checkpoints()
            if not fix_cps:
                return [{"actor": "coder", "type": "checkpoint", "round": base,
                         "why": "fix the requested findings"}]
            if (self.pr or {}).get("updated_seq", 0) < self.checkpoints[-1]["seq"]:
                return [{"actor": "coder", "type": "checkpoint", "round": self.checkpoint_round(False),
                         "why": "only if you changed code since the critic's review"},
                        {"actor": "coder", "type": "pr", "update": True,
                         "why": "push the reviewed fixes to the pull request"}]
            return [{"actor": "lead", "type": "finding_update", "items": self.unchecked_fix_findings(),
                     "why": "re-check each finding the fix round addressed"}]
        if not self.final_checkpoints():
            return [{"actor": "coder", "type": "checkpoint", "round": self.checkpoint_round(False),
                     "why": "keep building; mark the last checkpoint final"}]
        if not self.pr:
            return [{"actor": "coder", "type": "checkpoint", "round": self.checkpoint_round(True),
                     "why": "only if you changed code after the final review"},
                    {"actor": "coder", "type": "pr"}]
        if not self.reviews:
            return [{"actor": "lead", "type": "review_result",
                     "why": "run project-review-process on the pull request"}]
        todo = []
        stale = self.not_rechecked()
        if stale:
            todo.append({"actor": "lead", "type": "finding_update", "items": stale,
                         "why": "re-check each earlier finding at the pull request's head: "
                                "fixed with evidence, or open with a note"})
        if not self.review_at("after_pr"):
            todo.append({"actor": "lead", "type": "review_result",
                         "why": "optional: a new project-review-process review of the pull request"})
        blocking = [fid for fid in self.blocking_open() if fid not in stale]
        if blocking and self.fix_rounds < int(self.limit("fix_rounds", 1)):
            todo.append({"actor": "lead", "type": "fix_request", "items": blocking,
                         "why": "or record them as accepted_risk, or close as blocked"})
        in_round = set(self.unchecked_fix_findings()) if self.in_fix else set()
        unfiled = [fid for fid in self.undecided()
                   if self.findings[fid]["severity"] != "blocking" and fid not in stale
                   and fid not in in_round]
        if unfiled:
            todo.append({"actor": "lead", "type": "finding_update", "items": unfiled,
                         "why": "file or propose follow-ups for non-blocking findings"})
        if not self.acceptance:
            entry = {"actor": "lead", "type": "acceptance"}
            if self.not_verified():
                entry["why"] = (f"run 'cct.py verify' first: the check command(s) of "
                                f"{span(self.not_verified())} have not run at the last checkpoint")
            todo.append(entry)
        if not self.narrative:
            todo.append({"actor": "lead", "type": "narrative"})
        todo.append({"actor": "lead", "type": "close"})
        return todo

    def signals(self, now: Optional[str] = None) -> List[Dict[str, str]]:
        sig: List[Dict[str, str]] = []
        if self.closed:
            return sig
        stall = float(self.limit("stall_minutes", 20))
        idle = minutes_between(self.events[-1]["ts"], now or now_iso())
        if idle > stall:
            sig.append({"signal": "stall",
                        "detail": f"no recorded turn for {idle:.0f} min (limit {stall:.0f})"})
        for root, chain in self.reraise_chains().items():
            if len(chain) >= 2 and not any(self.items[i].get("decided_by") == "lead"
                                           for i in [root] + chain):
                sig.append({"signal": "loop",
                            "detail": f"{root} has been raised again {len(chain)} times"})
        rule = self.items_where(lambda i: i["state"] == "awaiting_ruling")
        if rule:
            sig.append({"signal": "blocker_dispute",
                        "detail": f"blocking critique(s) {span(rule)} need a ruling"})
        cps = self.checkpoints
        if len(cps) >= 2 and all(new_failures(c["data"]["tests"]) > 0 for c in cps[-2:]):
            sig.append({"signal": "tests_failing",
                        "detail": "the last two checkpoints reported failing tests that are not known failures"})
        if cps and cps[-1]["data"]["git"]["adds"] + cps[-1]["data"]["git"]["dels"] == 0:
            sig.append({"signal": "no_progress", "detail": "the last checkpoint changed no lines"})
        max_cp = self.limits.get("max_checkpoints")
        if max_cp and len(cps) > int(max_cp):
            sig.append({"signal": "budget",
                        "detail": f"{len(cps)} checkpoints exceed the limit of {max_cp}"})
        regret = self.criteria_regret()
        if regret["regressed"]:
            ids = [c["id"] for c in regret["regressed"]]
            sig.append({"signal": "criteria_regressed",
                        "detail": f"{span(ids)} regressed (passed -> failed); fix before new work"})
        if regret["layer1_failed"]:
            sig.append({"signal": "layer1_failed",
                        "detail": f"deterministic check(s) {span(regret['layer1_failed'])} failed"})
        return sig

    def reraise_chains(self) -> Dict[str, List[str]]:
        chains: Dict[str, List[str]] = {}
        for iid, item in self.items.items():
            root = item.get("reraises")
            while root and self.items.get(root, {}).get("reraises"):
                root = self.items[root]["reraises"]
            if root:
                chains.setdefault(root, []).append(iid)
        return chains


def append(run: Run, actor: str, kind: str, data: Dict[str, Any],
           rnd: Optional[str] = None, at: Optional[str] = None) -> Dict[str, Any]:
    event = {"seq": run.events[-1]["seq"] + 1, "ts": now_iso(at), "actor": actor,
             "type": kind, "data": data}
    if rnd:
        event["round"] = rnd
    if not run.dry:
        line = json.dumps(event, ensure_ascii=False, sort_keys=True)
        with open(run.path, "a", encoding="utf-8") as fh:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    run.events.append(event)
    run.apply(event)
    return event


# ---------------------------------------------------------------- validation

def check_turn(run: Run, turn: Dict[str, Any], actor: str
               ) -> Tuple[str, Dict[str, Any], Optional[str]]:
    """Validate one turn against the protocol and normalise it for the ledger."""
    kind = need(turn, "type", "turn")
    if kind == "verify":
        raise CctError("only 'cct.py verify' records a verify turn; run it instead of posting one")
    if kind not in ACTOR_OF or kind == "brief":
        raise CctError(f"unknown turn type '{kind}'")
    if ACTOR_OF[kind] != actor:
        raise CctError(f"a {kind} turn comes from the {ACTOR_OF[kind]}, not the {actor}")
    where = f"{actor} {kind}"
    if run.closed:
        raise CctError("the run is closed")
    exp = run.expectations()
    expected = [e for e in exp if e["actor"] == actor and e["type"] == kind]
    if not expected and not (actor == "lead" and kind in LEAD_ANYTIME):
        wanted = "; ".join(f"{e['actor']} {e['type']}" for e in exp) or "nothing"
        raise CctError(f"{where} is out of turn; expected: {wanted}")
    data: Dict[str, Any] = {}
    rnd: Optional[str] = None

    if kind == "plan":
        data["summary"] = need(turn, "summary", where)
        units = list_of(turn, "units", where, dict, nonempty=True)
        for n, unit in enumerate(units, 1):
            need(unit, "name", f"{where} unit {n}")
            need(unit, "purpose", f"{where} unit {n}")
        data["units"] = [{"name": u["name"], "purpose": u["purpose"]} for u in units]
        lenses = need(turn, "lenses", where, dict)
        required = CORE_LENSES + [l for l in run.brief.get("extra_lenses", [])]
        missing = [l for l in required if not isinstance(lenses.get(l), str) or not lenses[l].strip()]
        if missing:
            raise CctError(f"{where}: say how the plan handles each lens (or 'n/a: why'); "
                           f"missing: {', '.join(missing)}")
        data["lenses"] = {l: lenses[l] for l in required}
        data["checkpoints"] = list_of(turn, "checkpoints", where, str, nonempty=True)
        data["tests"] = list_of(turn, "tests", where, str, required=False)
        if turn.get("plan_file"):
            data["plan_file"] = rel_existing(run, need(turn, "plan_file", where), where)
        rnd = "plan"

    elif kind == "review":
        rnd = run.pending_review
        data["summary"] = need(turn, "summary", where)
        items = list_of(turn, "items", where, dict)
        base = len(run.items)
        normalised = []
        for n, item in enumerate(items, 1):
            iw = f"{where} item {n}"
            entry = {
                "id": f"C{base + n:02d}",
                "lens": one_of(need(item, "lens", iw), CORE_LENSES + EXTRA_LENSES, iw),
                "severity": one_of(need(item, "severity", iw), SEVERITIES, iw),
                "title": need(item, "title", iw),
                "detail": text_of(item, "detail", iw),
                "where": text_of(item, "where", iw),
                "suggestion": text_of(item, "suggestion", iw),
                "confidence": one_of(item.get("confidence", "likely"), CONFIDENCE, iw),
            }
            if entry["severity"] == "blocking":
                check_blocking(entry, rnd, iw)
            if item.get("reraises"):
                prior = run.items.get(item["reraises"])
                if not prior:
                    raise CctError(f"{iw}: reraises unknown item {item['reraises']}")
                if prior["state"] not in REOPENABLE or prior.get("decided_by") == "lead":
                    raise CctError(f"{iw}: {item['reraises']} is {prior['state']}"
                                   + (" by a lead ruling" if prior.get("decided_by") == "lead" else "")
                                   + "; only a critique the coder did not take in full can be raised again")
                entry["reraises"] = item["reraises"]
                entry["new_evidence"] = need(item, "new_evidence", iw)
            normalised.append(entry)
        data["items"] = normalised
        if turn.get("verdict"):
            data["verdict"] = text_of(turn, "verdict", where)
        checks = validate_criteria_checks(run, turn, where)
        if checks:
            data["criteria_checks"] = checks

    elif kind in ("response", "final_call"):
        state = "awaiting_decision" if kind == "response" else "awaiting_final_call"
        pending = run.items_where(lambda i: i["state"] == state)
        decisions = list_of(turn, "decisions", where, dict)
        got = [d.get("item") for d in decisions]
        if sorted(map(str, got)) != sorted(pending):
            raise CctError(f"{where}: answer exactly {span(pending)}; got "
                           f"{', '.join(map(str, got)) or 'none'}")
        for dec in decisions:
            dw = f"{where} {dec['item']}"
            one_of(need(dec, "decision", dw), DECISIONS, dw)
            if dec["decision"] != "accept":
                need(dec, "rationale", dw)
            text_of(dec, "rationale", dw)
        data["decisions"] = [{k: d[k] for k in ("item", "decision", "rationale") if k in d}
                             for d in decisions]
        if turn.get("note"):
            data["note"] = text_of(turn, "note", where)
        rnd = run.items[pending[0]]["round"]

    elif kind == "rebuttal":
        pending = run.items_where(lambda i: i["state"] == "awaiting_rebuttal")
        positions = list_of(turn, "positions", where, dict)
        got = [p.get("item") for p in positions]
        if sorted(map(str, got)) != sorted(pending):
            raise CctError(f"{where}: give a last word on exactly {span(pending)}")
        for pos in positions:
            pw = f"{where} {pos['item']}"
            one_of(need(pos, "position", pw), POSITIONS, pw)
            if pos["position"] != "withdraw":
                need(pos, "argument", pw)
            elif "argument" in pos:
                text_of(pos, "argument", pw)
            if pos["position"] == "amend":
                need(pos, "amended_suggestion", pw)
            elif "amended_suggestion" in pos:
                text_of(pos, "amended_suggestion", pw)
        data["positions"] = [{k: p[k] for k in ("item", "position", "argument", "amended_suggestion")
                              if k in p} for p in positions]
        rnd = run.items[pending[0]]["round"]

    elif kind == "checkpoint":
        final = turn.get("final", False)
        if not isinstance(final, bool):
            raise CctError(f"{where}: 'final' must be true or false")
        rnd = run.checkpoint_round(final)
        data["title"] = need(turn, "title", where)
        data["notes"] = text_of(turn, "notes", where)
        data["final"] = rnd.startswith("final")
        tests = need(turn, "tests", where, dict)
        clean_tests: Dict[str, Any] = {}
        if "not_run" in tests:
            if "passed" in tests or "failed" in tests:
                raise CctError(f"{where} tests: do not mix 'not_run' with 'passed' or 'failed'")
            clean_tests["not_run"] = need(tests, "not_run", f"{where} tests")
        else:
            for key in ("passed", "failed"):
                val = need(tests, key, f"{where} tests", int)
                if val < 0:
                    raise CctError(f"{where} tests: '{key}' must be non-negative")
                clean_tests[key] = val
        check_known_failures(tests, f"{where} tests")
        if tests.get("known_failures"):
            clean_tests["known_failures"] = [
                {"test": e["test"].strip(), "evidence": e["evidence"]}
                for e in tests["known_failures"]
            ]
        if "command" in tests and tests["command"] is not None:
            clean_tests["command"] = text_of(tests, "command", f"{where} tests")
        data["tests"] = clean_tests
        data["deviations"] = list_of(turn, "deviations", where, str, required=False)
        addresses = list_of(turn, "addresses", where, str, required=False)
        for fid in addresses:
            if fid not in run.findings:
                raise CctError(f"{where}: 'addresses' names unknown finding {fid}")
        if addresses:
            data["addresses"] = sorted(set(addresses), key=id_order)
        checks = validate_criteria_checks(run, turn, where)
        if checks:
            data["criteria_checks"] = checks
        if data["final"] or run.in_fix:
            # Both kinds go out with the pull request, and nothing after them
            # could repair the run's record.
            problems = readiness_problems(run, tests, checks)
            if problems:
                raise CctError(f"{where}: a {'fix-round' if run.in_fix else 'final'} checkpoint must "
                               f"be ready to ship: {'; '.join(problems)}")
        data["git"] = checkpoint_git(run, rnd)

    elif kind == "pr":
        update = turn.get("update", False)
        if not isinstance(update, bool) or update != bool(expected[0].get("update")):
            raise CctError(f"{where}: " + ("record the fix push with \"update\": true"
                                           if expected[0].get("update") else
                                           "there is no pull request to update yet"))
        if not update:
            data["url"] = web_link(turn, "url", where)
            existing = run.brief.get("pull_request")
            if existing:
                if data["url"].rstrip("/") != existing["url"].rstrip("/"):
                    raise CctError(f"{where}: the brief names the existing pull request "
                                   f"{existing['url']}; push to that one and record it, do not "
                                   "open another")
                data["existing"] = True
        elif "url" in turn:
            data["url"] = web_link(turn, "url", where)
        if "title" in turn:
            data["title"] = text_of(turn, "title", where)
        if "number" in turn:
            data["number"] = need(turn, "number", where, int)
        if "draft" in turn:
            if not isinstance(turn["draft"], bool):
                raise CctError(f"{where}: 'draft' must be true or false")
            data["draft"] = turn["draft"]
        if update:
            data["update"] = True
            rnd = f"fix{run.fix_rounds}"
        repo = run.brief["repo"]["path"]
        problem = worktree_problem(repo)
        if problem:
            raise CctError(f"{where}: {problem}")
        head = git(repo, "rev-parse", "HEAD")
        if head != run.reviewed_head():
            raise CctError(f"{where}: HEAD has commits the critic has not reviewed; record a "
                           "checkpoint for them first")
        data["head_sha"] = head
        upstream = git(repo, "rev-parse", "@{u}", check=False)
        if upstream and upstream != head:
            data["warning"] = "the remote branch differs from the local HEAD; push before review"

    elif kind == "intervention":
        data["reason"] = one_of(need(turn, "reason", where), INTERVENTION_REASONS, where)
        data["summary"] = need(turn, "summary", where)
        rulings = list_of(turn, "rulings", where, dict, required=False)
        seen = set()
        for rule in rulings:
            iid = rule.get("item")
            rw = f"{where} ruling {iid}"
            item = run.items.get(iid)
            if not item:
                raise CctError(f"{rw}: unknown item")
            if iid in seen:
                raise CctError(f"{rw}: ruled twice in one intervention")
            seen.add(iid)
            if item["state"] != "awaiting_ruling" and item["state"] not in DONE:
                raise CctError(f"{rw}: it is {item['state'].replace('_', ' ')}; let that turn "
                               "finish, then rule")
            one_of(need(rule, "decision", rw), DECISIONS, rw)
            need(rule, "rationale", rw)
        data["rulings"] = [{k: r[k] for k in ("item", "decision", "rationale")} for r in rulings]
        data["actions"] = list_of(turn, "actions", where, str, required=False)
        if "waive_tests" in turn:
            if not isinstance(turn["waive_tests"], bool):
                raise CctError(f"{where}: 'waive_tests' must be true or false")
            data["waive_tests"] = turn["waive_tests"]
        if rulings:
            rnd = run.items[rulings[0]["item"]]["round"]

    elif kind == "note":
        data["text"] = need(turn, "text", where)

    elif kind == "limits":
        data["limits"] = validate_limits(need(turn, "limits", where, dict), where, nonempty=True)
        data["reason"] = need(turn, "reason", where)

    elif kind == "review_result":
        ran = turn.get("ran", True)
        if not isinstance(ran, bool):
            raise CctError(f"{where}: 'ran' must be true or false")
        stage = one_of(turn.get("stage", "after_pr"), REVIEW_STAGES, f"{where} stage")
        if run.review_at(stage):
            raise CctError(f"{where}: the review result is already recorded"
                           + (" for a review from before the run" if stage == "before_run" else ""))
        if stage == "before_run":
            if not ran:
                raise CctError(f"{where}: record a review from before the run only when it ran")
            if run.pr:
                raise CctError(f"{where}: a review from before the run is recorded before the pull "
                               "request turn; record this one without 'stage'")
        elif ran and not run.pr:
            raise CctError(f"{where}: record a review that ran once the pull request is open; for a "
                           "review that ran before this run, add \"stage\": \"before_run\"")
        data["ran"] = ran
        data["stage"] = stage
        if not ran:
            data["reason"] = need(turn, "reason", where)
            data["findings"] = []
        else:
            data["verdict"] = one_of(need(turn, "verdict", where), REVIEW_VERDICTS, where)
            data["guide"] = text_of(turn, "guide", where) or "pull-requests"
            data["reviewers"] = list_of(turn, "reviewers", where, str, nonempty=True)
            data["skipped"] = list_of(turn, "skipped", where, str, required=False)
            for key in ("head_sha", "source"):
                if turn.get(key):
                    data[key] = text_of(turn, key, where)
            findings = []
            base = len(run.findings)
            for n, f in enumerate(list_of(turn, "findings", where, dict, required=False), 1):
                fw = f"{where} finding {n}"
                entry = {
                    "id": f"F{base + n}",
                    "severity": one_of(need(f, "severity", fw), SEVERITIES, fw),
                    "confidence": one_of(f.get("confidence", "likely"), CONFIDENCE, fw),
                    "title": need(f, "title", fw),
                    "where": text_of(f, "where", fw),
                    "scenario": text_of(f, "scenario", fw),
                    "direction": text_of(f, "direction", fw),
                }
                if f.get("ref"):
                    entry["ref"] = text_of(f, "ref", fw)
                if f.get("matches_item"):
                    if f["matches_item"] not in run.items:
                        raise CctError(f"{fw}: matches unknown item {f['matches_item']}")
                    entry["matches_item"] = f["matches_item"]
                findings.append(entry)
            data["findings"] = findings
        if turn.get("report_file"):
            data["report_file"] = rel_existing(run, need(turn, "report_file", where), where)

    elif kind == "fix_request":
        ids = list_of(turn, "findings", where, str, nonempty=True)
        if not run.review_ran():
            raise CctError(f"{where}: record the project review first")
        if not run.pr:
            raise CctError(f"{where}: a fix round starts after the pull request turn; until then "
                           "the findings of an earlier review are part of the brief")
        if run.in_fix:
            raise CctError(f"{where}: fix round {run.fix_rounds} is still open")
        if run.items_where(lambda i: i["state"] not in DONE) or run.pending_review:
            raise CctError(f"{where}: let the open coder-critic turn finish first")
        if run.fix_rounds >= int(run.limit("fix_rounds", 1)):
            raise CctError(f"{where}: the brief allows {run.limit('fix_rounds', 1)} fix round(s); "
                           "raise the limit with a 'limits' turn first")
        ids = list(dict.fromkeys(ids))
        for fid in ids:
            # Any open finding: the blocking ones must be fixed, and the lead may add
            # others that are worth fixing in the same round.
            if fid not in run.findings or run.findings[fid]["status"] != "open":
                raise CctError(f"{where}: {fid} is not an open review finding")
        data["findings"] = ids
        data["note"] = text_of(turn, "note", where)

    elif kind == "finding_update":
        if not run.findings:
            raise CctError(f"{where}: there are no review findings to update")
        updates = list_of(turn, "updates", where, dict, nonempty=True)
        for upd in updates:
            uw = f"{where} {upd.get('finding')}"
            if upd.get("finding") not in run.findings:
                raise CctError(f"{uw}: unknown finding")
            one_of(need(upd, "status", uw), FINDING_STATUS, uw)
            if upd["status"] == "issue_filed":
                web_link(upd, "issue_url", uw)
            if upd["status"] == "fixed":
                need(upd, "evidence", uw)
            if upd["status"] in ("accepted_risk", "wont_fix", "proposed"):
                need(upd, "note", uw)
            if upd["status"] == "open" and not str(upd.get("note") or "").strip():
                raise CctError(f"{uw}: 'note' is required for open: say what is left and why it "
                               "stays open")
            for key in ("issue_url", "evidence", "note"):
                text_of(upd, key, uw)
            if upd.get("matches_item") and upd["matches_item"] not in run.items:
                raise CctError(f"{uw}: matches unknown item {upd['matches_item']}")
        data["updates"] = [{k: u[k] for k in ("finding", "status", "issue_url", "evidence", "note",
                                               "matches_item") if u.get(k)} for u in updates]

    elif kind == "acceptance":
        criteria = list_of(turn, "criteria", where, dict)
        known = [c["id"] for c in run.brief["acceptance_criteria"]]
        got = [c.get("id") for c in criteria]
        if sorted(map(str, got)) != sorted(known):
            raise CctError(f"{where}: give a status for each of {', '.join(known)}")
        for c in criteria:
            cw = f"{where} {c['id']}"
            one_of(need(c, "status", cw), CRITERION_STATUS, cw)
            need(c, "evidence", cw)
        data["criteria"] = [{k: c[k] for k in ("id", "status", "evidence")} for c in criteria]
        gains = [g["id"] for g in (run.brief.get("competing_plans") or {}).get("gains", [])]
        checked = list_of(turn, "plan_gains", where, dict, required=False)
        if sorted(str(g.get("id")) for g in checked) != sorted(gains):
            raise CctError(f"{where}: " + (f"say in 'plan_gains' whether each of {', '.join(gains)} "
                                           "held in the final code" if gains else
                                           "the brief has no competing-plan gains; remove "
                                           "'plan_gains'"))
        for g in checked:
            gw = f"{where} {g['id']}"
            if not isinstance(g.get("held"), bool):
                raise CctError(f"{gw}: 'held' must be true or false")
            need(g, "evidence", gw)
        if checked:
            data["plan_gains"] = [{k: g[k] for k in ("id", "held", "evidence")} for g in checked]

    elif kind == "narrative":
        data["summary"] = need(turn, "summary", where)
        if len(data["summary"].split()) > 130:
            raise CctError(f"{where}: keep the summary under 130 words; details belong in the rounds")
        data["next_steps"] = list_of(turn, "next_steps", where, str, required=False)

    elif kind == "close":
        data["outcome"] = one_of(need(turn, "outcome", where), OUTCOMES, where)
        data["note"] = text_of(turn, "note", where)
        check_close(run, data["outcome"], where)
    return kind, data, rnd


def check_blocking(item: Dict[str, Any], rnd: Optional[str], where: str) -> None:
    """A critique that stops the work must say where and how it fails."""
    for key in ("where", "detail"):
        if not item[key].strip():
            raise CctError(f"{where}: a blocking critique needs '{key}': "
                           + ("the file and line, plan unit or checkpoint" if key == "where" else
                              "the failing scenario and the evidence for it"))
    if item["confidence"] == "possible" and rnd != "plan" and item["lens"] not in PROTECTED_LENSES:
        raise CctError(f"{where}: a blocking critique on a checkpoint cannot be only 'possible' "
                       f"outside {', '.join(PROTECTED_LENSES)}; show it with a probe or a traced "
                       "path, or make it should_fix")


def check_known_failures(tests: Dict[str, Any], where: str) -> None:
    known = list_of(tests, "known_failures", where, dict, required=False)
    if known and "not_run" in tests:
        raise CctError(f"{where}: 'known_failures' needs a run that counted them")
    names = []
    for n, entry in enumerate(known, 1):
        names.append(need(entry, "test", f"{where} known_failures[{n}]").strip())
        need(entry, "evidence", f"{where} known_failures[{n}]")
    if len(set(names)) != len(names):
        raise CctError(f"{where}: 'known_failures' names a test twice")
    if len(names) > tests.get("failed", 0):
        raise CctError(f"{where}: 'known_failures' names {len(names)} test(s) but only "
                       f"{tests['failed']} failed; list one entry for each test that failed")


def new_failures(tests: Dict[str, Any]) -> int:
    """Failed tests the coder did not show failing without the change too."""
    return (tests.get("failed") or 0) - len(tests.get("known_failures") or [])


def readiness_problems(run: Run, tests: Dict[str, Any], pending: Sequence[Dict[str, Any]] = (),
                       settled: Sequence[str] = ()) -> List[str]:
    """What the tests and criteria checks of a checkpoint leave unproven.

    `pending` are the checks of a turn not recorded yet; `settled` are criteria
    whose regression the lead has since cleared.
    """
    problems = []
    if not run.tests_waived:
        fix = ("run them, or if this change has nothing to test the lead records an intervention "
               "with \"waive_tests\": true")
        if "not_run" in tests:
            problems.append(f"the tests did not run ({tests['not_run']}); {fix}")
        elif not tests["passed"]:
            problems.append(f"no test passed; {fix}")
    failures = new_failures(tests)
    if failures > 0:
        problems.append(f"{failures} test(s) fail; fix them, or list each one that also fails "
                        "without this change in tests.known_failures")
    regret = run.criteria_regret(pending)
    if regret["layer1_failed"]:
        problems.append(f"deterministic check(s) {span(regret['layer1_failed'])} failed when last "
                        "run; fix them and report the passing run in criteria_checks")
    regressed = [c["id"] for c in regret["regressed"]
                 if c["id"] not in regret["layer1_failed"] and c["id"] not in settled]
    if regressed:
        problems.append(f"{span(regressed)} passed before and now fail")
    return problems


def check_close(run: Run, outcome: str, where: str) -> None:
    if outcome == "abandoned":
        return
    if not run.narrative:
        raise CctError(f"{where}: record a narrative before closing")
    if outcome != "ready_to_merge":
        return
    problems = []
    if not run.pr:
        problems.append("there is no pull request")
    if run.pending_review:
        problems.append(f"{round_label(run.pending_review)} is waiting for the critic's review")
    if run.pr and run.reviewed_head() and run.pr.get("head_sha") != run.reviewed_head():
        problems.append("the pull request does not have the last reviewed checkpoint; "
                        "push a pr update first")
    if run.in_fix:
        problems.append(f"fix round {run.fix_rounds} is still open "
                        f"({span(run.unchecked_fix_findings())} not re-checked)")
    if not run.review_ran():
        problems.append("the project review has not run")
    stale = run.not_rechecked()
    if stale:
        problems.append(f"{span(stale)} were not re-checked at the pull request's head")
    if run.items_where(lambda i: i["state"] not in DONE):
        problems.append("some critiques are not settled")
    stuck = [fid for fid, f in run.findings.items()
             if f["severity"] == "blocking" and f["status"] not in ("fixed", "accepted_risk")]
    if stuck:
        problems.append(f"{', '.join(stuck)} still block the merge")
    still_open = [fid for fid, f in run.findings.items()
                  if f["status"] == "open" and f["severity"] != "blocking"]
    if still_open:
        problems.append(f"{', '.join(still_open)} are still open (file or propose a follow-up, or "
                        "record accepted_risk or wont_fix)")
    if not run.acceptance:
        problems.append("the acceptance criteria are not checked")
    elif any(c["status"] == "unmet" for c in run.acceptance["criteria"]):
        problems.append("an acceptance criterion is unmet")
    if run.checkpoints:
        # The lead's own later verdict settles a criterion that is read, not
        # run. Nothing written settles a failing deterministic check.
        met = {c["id"] for c in (run.acceptance or {}).get("criteria", []) if c["status"] == "met"}
        settled = [c["id"] for c in run.criteria_regret()["regressed"]
                   if c["id"] in met and c["seq"] < run.acceptance_seq]
        problems += readiness_problems(run, run.checkpoints[-1]["data"]["tests"], settled=settled)
    if problems:
        raise CctError(f"{where}: not ready to merge: {'; '.join(problems)}. "
                       "Close as needs_attention or blocked instead")


def validate_criteria_checks(run: Run, turn: Dict[str, Any], where: str) -> List[Dict[str, Any]]:
    raw = list_of(turn, "criteria_checks", where, dict, required=False)
    if not raw:
        return []
    known = {c["id"] for c in run.brief.get("acceptance_criteria", [])}
    seen = set()
    out: List[Dict[str, Any]] = []
    for n, entry in enumerate(raw, 1):
        cw = f"{where} criteria_checks[{n}]"
        cid = need(entry, "id", cw)
        if cid not in known:
            raise CctError(f"{cw}: unknown acceptance criterion '{cid}'")
        if cid in seen:
            raise CctError(f"{cw}: duplicate criterion '{cid}' in one turn")
        seen.add(cid)
        passed = entry.get("passed")
        if not isinstance(passed, bool):
            raise CctError(f"{cw}: 'passed' must be true or false")
        evidence = need(entry, "evidence", cw)
        out.append({"id": cid, "passed": passed, "evidence": evidence})
    return out


def rel_existing(run: Run, path: str, where: str) -> str:
    target = (run.dir / path).resolve()
    if not target.exists():
        raise CctError(f"{where}: {path} does not exist in the run folder")
    if not target.is_file():
        raise CctError(f"{where}: {path} must be a regular file inside the run folder")
    try:
        return str(target.relative_to(run.dir))
    except ValueError as exc:
        raise CctError(f"{where}: {path} must be inside the run folder") from exc


def checkpoint_git(run: Run, rnd: str) -> Dict[str, Any]:
    repo = run.brief["repo"]["path"]
    problem = worktree_problem(repo)
    if problem:
        raise CctError(f"checkpoint: {problem}")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    head = git(repo, "rev-parse", "HEAD")
    start = run.reviewed_head() or run.brief["repo"]["base_sha"]
    if head == start:
        raise CctError("checkpoint: no new commits since the last checkpoint")
    files = numstat(repo, f"{start}..{head}")
    patch_rel = f"diffs/{rnd}.patch"
    if not run.dry:
        (run.dir / "diffs").mkdir(exist_ok=True)
        (run.dir / patch_rel).write_text(git(repo, "diff", "-M", f"{start}..{head}") + "\n",
                                         encoding="utf-8")
    info = {
        "from": start, "head": head, "branch": branch,
        "commits": int(git(repo, "rev-list", "--count", f"{start}..{head}") or 0),
        "adds": sum(f["adds"] for f in files), "dels": sum(f["dels"] for f in files),
        "files": len(files), "patch": patch_rel,
    }
    expected = run.brief["repo"].get("branch")
    if expected and branch != expected:
        info["warning"] = f"checked out '{branch}', the brief names '{expected}'"
    return info


# ------------------------------------------------------------------ commands

def cmd_init(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir).resolve()
    brief = read_json(Path(args.brief))
    where = "brief"
    for key in ("title", "outcome"):
        need(brief, key, where)
    criteria = need(brief, "acceptance_criteria", where, list)
    if not criteria:
        raise CctError("brief: list at least one acceptance criterion")
    normalised_criteria = []
    seen_ids = set()
    for n, c in enumerate(criteria, 1):
        cw = f"brief criterion {n}"
        if isinstance(c, dict):
            cid = need(c, "id", cw).strip() if c.get("id") is not None else f"A{n}"
            entry = {"id": cid, "text": need(c, "text", cw)}
            if c.get("layer") is not None:
                raw_layer = str(c["layer"]).strip().lower()
                if raw_layer not in LAYER_ALIASES:
                    raise CctError(
                        f"{cw}: 'layer' must be deterministic/L1 or semantic/L2"
                    )
                entry["layer"] = LAYER_ALIASES[raw_layer]
            if c.get("check") is not None:
                entry["check"] = need(c, "check", cw)
            normalised_criteria.append(entry)
        elif isinstance(c, str) and c.strip():
            cid = f"A{n}"
            normalised_criteria.append({"id": cid, "text": c})
        else:
            raise CctError(f"{cw}: must be a non-empty string or JSON object")
        if cid in seen_ids:
            raise CctError(f"{cw}: duplicate acceptance criterion id '{cid}'")
        seen_ids.add(cid)
    brief["acceptance_criteria"] = normalised_criteria
    for key in ("features", "non_goals", "constraints"):
        brief[key] = list_of(brief, key, where, str, required=False)
    repo = need(brief, "repo", where, dict)
    for key in ("path", "base", "branch"):
        need(repo, key, "brief.repo")
    for key in ("base", "branch"):
        val = repo[key]
        if val.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in val):
            raise CctError(f"brief.repo.{key}: '{val}' must not start with '-' or contain whitespace")
    repo["path"] = str(Path(repo["path"]).resolve())
    top = Path(git(repo["path"], "rev-parse", "--show-toplevel")).resolve()
    if run_dir == top or top in run_dir.parents:
        raise CctError("keep the run folder outside the checkout so it never enters the PR")
    if not git(repo["path"], "rev-parse", "--verify", "--quiet", f"{repo['base']}^{{commit}}", check=False):
        raise CctError(f"brief.repo: the base '{repo['base']}' is not a commit in {repo['path']}")
    workers = need(brief, "workers", where, dict)
    for role in ("coder", "critic"):
        need(need(workers, role, "brief.workers", dict), "model", f"brief.workers.{role}")
    for lens in list_of(brief, "extra_lenses", where, str, required=False):
        one_of(lens, EXTRA_LENSES, "brief.extra_lenses")
    brief.setdefault("extra_lenses", [])
    limits = validate_limits(brief.setdefault("limits", {}), "brief")
    brief["limits"] = limits
    if brief.get("pull_request") is not None:
        existing = need(brief, "pull_request", where, dict)
        entry = {"url": web_link(existing, "url", "brief.pull_request")}
        if existing.get("number") is not None:
            entry["number"] = need(existing, "number", "brief.pull_request", int)
        brief["pull_request"] = entry
    brief.setdefault("follow_up_issues", "file")
    one_of(brief["follow_up_issues"], ["file", "propose"], "brief.follow_up_issues")
    repo["base_sha"], fork, notes = run_start(repo, existing_pr=bool(brief.get("pull_request")))
    if fork != repo["base_sha"]:
        repo["pr_base_sha"] = fork  # where the pull request's whole change starts
    started_at = now_iso(args.at)
    if run_dir.exists() and any(run_dir.iterdir()):
        raise CctError(f"{run_dir} is not empty; use a new run folder")
    brief["competing_plans"] = competing_plans(run_dir, brief)
    for sub in ("turns", "diffs", "roles"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    for name in ROLE_FILES:
        shutil.copyfile(SKILL_DIR / "references" / name, run_dir / "roles" / name)
    (run_dir / "brief.md").write_text(brief_markdown(brief), encoding="utf-8")
    event = {"seq": 1, "ts": started_at, "actor": "lead", "type": "brief", "data": brief}
    (run_dir / LEDGER).write_text(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n",
                                  encoding="utf-8")
    print(f"Run folder ready: {run_dir}")
    print(f"Base commit: {repo['base_sha'][:10]}; checkpoint diffs and the report count the "
          f"commits of {repo['branch']} after it.")
    for note in notes:
        print(f"Note: {note}")
    plans = brief["competing_plans"]
    if "skipped" in plans:
        print("Note: drawn for competing plans and skipped; the trial counts it as drawn")
    elif plans.get("gains"):
        print("Note: say in the acceptance turn's plan_gains whether "
              f"{span([g['id'] for g in plans['gains']])} held in the final code")
    print(f"Next: start the coder with the turn brief from 'cct.py turn {run_dir} --for coder'.")


def plan_drawn(run_dir: Path, brief: Dict[str, Any]) -> bool:
    """Whether the trial picks this run. The same names always draw the same,
    so running init again cannot draw again."""
    seed = f"{brief['repo']['branch']}\n{run_dir.name}".encode("utf-8")
    return int(hashlib.sha256(seed).hexdigest(), 16) % 100 < PLAN_DRAW_PERCENT


def competing_plans(run_dir: Path, brief: Dict[str, Any]) -> Dict[str, Any]:
    """Check the brief's competing_plans against the draw; return what the ledger keeps."""
    where = "brief.competing_plans"
    given = brief.get("competing_plans")
    if given is not None and not isinstance(given, dict):
        raise CctError(f"{where}: must be an object")
    given = given or {}
    if not isinstance(given.get("requested", False), bool):
        raise CctError(f"{where}: 'requested' must be true or false")
    if given.get("requested"):
        arm = "requested"
    elif brief.get("pull_request"):
        arm = "not_eligible"
    else:
        arm = "drawn" if plan_drawn(run_dir, brief) else "not_drawn"
    if arm in ("not_eligible", "not_drawn"):
        if given:
            raise CctError(f"{where}: this run was not drawn for competing plans; remove the field, "
                           "or set \"requested\": true when the person asked for them")
        return {"arm": arm}
    if "skipped" in given:
        if arm == "requested":
            raise CctError(f"{where}: give either 'requested' or 'skipped'")
        return {"arm": arm, "skipped": need(given, "skipped", where)}
    if not set(given) - {"requested"}:
        raise CctError(f"this run {'was drawn' if arm == 'drawn' else 'is marked'} for competing "
                       f"plans. Follow {SKILL_DIR / 'references' / 'alternatives.md'}, add "
                       "'competing_plans' to the brief and run init again with the same run folder "
                       "and branch names")
    out: Dict[str, Any] = {"arm": arm}
    for key in ("usual", "chosen"):
        out[key] = one_of(need(given, key, where), ["A", "B"], f"{where}.{key}")
    models = need(given, "models", where, dict)
    out["models"] = {k: need(models, k, f"{where}.models") for k in ("A", "B", "judge", "reviewer")}
    minutes = given.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) \
            or not math.isfinite(minutes) or minutes <= 0:
        raise CctError(f"{where}: 'minutes' must be the minutes from starting the planners to the "
                       "decision")
    out["minutes"] = minutes
    out["gains"] = []
    for n, g in enumerate(list_of(given, "gains", where, dict), 1):
        gw = f"{where} gain {n}"
        gain = {"id": f"G{n}", "kind": one_of(need(g, "kind", gw), GAIN_KINDS, gw),
                "text": need(g, "text", gw), "evidence": need(g, "evidence", gw)}
        if not isinstance(g.get("review_found"), bool):
            raise CctError(f"{gw}: 'review_found' must be true or false: whether the review of the "
                           "usual plan alone raised it too")
        gain["review_found"] = g["review_found"]
        out["gains"].append(gain)
    if out["chosen"] != out["usual"] and not out["gains"]:
        raise CctError(f"{where}: the other plan was chosen, so list what it gained")
    return out


def run_start(repo: Dict[str, Any], existing_pr: bool) -> Tuple[str, str, List[str]]:
    """Where the run starts, where the work branch leaves the base, and notes for the lead.

    Without an existing pull request the run starts where the work branch leaves
    the base, or the base's remote-tracking branch when that is newer, so a stale
    local base adds no commits of others, and commits already on the branch are
    the run's: the critic sees them in the first checkpoint. For an existing pull
    request it starts at the pull request's head on the remote, so its earlier
    commits are not counted as the run's and local commits not pushed yet are.
    """
    path, branch, base = repo["path"], repo["branch"], repo["base"]
    head = git(path, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}", check=False)
    if not head:
        raise CctError(f"brief.repo: the work branch '{branch}' does not exist in {path}; create it "
                       "first, then run init")
    bases = [base]
    upstream = git(path, "rev-parse", "--verify", "--quiet", f"{base}@{{upstream}}", check=False)
    if upstream:
        bases.append(upstream)
    # One merge-base against both: the newest commit the branch shares with either.
    fork = git(path, "merge-base", head, *bases, check=False)
    if not fork:
        raise CctError(f"brief.repo: the work branch '{branch}' shares no history with '{base}'")
    count = lambda rng: int(git(path, "rev-list", "--count", rng) or 0)  # noqa: E731
    if not existing_pr:
        ahead = count(f"{fork}..{head}")
        notes = [f"{branch} already has {ahead} commit(s) that are not on {base}; they count as "
                 "the run's, and the critic sees them in the first checkpoint"] if ahead else []
        return fork, fork, notes
    # The pull request's branch must not be older here than on the remote, or the
    # remote's commits would count as the run's once the coder pulls. Compare with
    # the remote branch of the same name, not the upstream: a branch made from
    # origin/main tracks origin/main until it is pushed with -u.
    remote = git(path, "config", "--get", f"branch.{branch}.remote", check=False)
    name = f"{remote if remote not in ('', '.') else 'origin'}/{branch}"
    theirs = git(path, "rev-parse", "--verify", "--quiet", f"refs/remotes/{name}^{{commit}}",
                 check=False)
    if not theirs:
        return head, fork, []
    behind = count(f"{head}..{theirs}")
    if behind:
        raise CctError(f"brief.repo: the pull request's branch '{branch}' is {behind} commit(s) "
                       f"behind {name}; update it first (for example 'git merge --ff-only "
                       f"{name}'), so the run counts only its own commits")
    ahead = count(f"{theirs}..{head}")
    notes = [f"{ahead} commit(s) of {branch} are not on {name} yet; they count as the run's, and "
             "the critic sees them in the first checkpoint"] if ahead else []
    return theirs, fork, notes


def brief_markdown(brief: Dict[str, Any]) -> str:
    lines = [f"# {brief['title']}", "", brief["outcome"], ""]
    if brief.get("features"):
        lines += ["## Features", ""] + [f"- {f}" for f in brief["features"]] + [""]
    lines += ["## Acceptance criteria", ""]
    for c in brief["acceptance_criteria"]:
        tag = ""
        if c.get("layer") == "deterministic":
            tag = f" [L1 deterministic: `{c['check']}`]" if c.get("check") else " [L1 deterministic]"
        elif c.get("layer") == "semantic":
            tag = " [L2 semantic]"
        lines.append(f"- **{c['id']}**{tag} {c['text']}")
    lines.append("")
    if brief.get("non_goals"):
        lines += ["## Non-goals", ""] + [f"- {g}" for g in brief["non_goals"]] + [""]
    if brief.get("constraints"):
        lines += ["## Constraints", ""] + [f"- {c}" for c in brief["constraints"]] + [""]
    ctx = brief.get("context") or {}
    if ctx:
        lines += ["## How this fits the larger plan", ""]
        lines += [f"- {str(k).replace('_', ' ').capitalize()}: {v}" for k, v in ctx.items()] + [""]
    repo = brief["repo"]
    lines += ["## Repository", "",
              f"- Checkout: `{repo['path']}`",
              f"- Base: `{repo['base']}`; the run starts at `{repo['base_sha'][:10]}`",
              f"- Work branch: `{repo['branch']}`"]
    if brief.get("pull_request"):
        lines.append(f"- Pull request: {pr_name(brief['pull_request'])} already exists. Push to it; "
                     "do not open another")
    lines.append("")
    lenses = CORE_LENSES + brief.get("extra_lenses", [])
    lines += ["## Review lenses", "", ", ".join(LENS_LABELS[l] for l in lenses), ""]
    return "\n".join(lines)


def pr_name(pr: Dict[str, Any]) -> str:
    return (f"#{pr['number']} ({pr['url']})" if pr.get("number") else pr["url"])


def cmd_post(args: argparse.Namespace) -> None:
    run = Run(Path(args.run_dir))
    source = None if args.file == "-" else Path(args.file).resolve()
    if source and source.name.endswith("-next.json"):
        owner = source.name[: -len("-next.json")]
        if owner in ("coder", "critic") and owner != args.actor:
            raise CctError(f"{source.name} is the {owner}'s turn file; post it with --actor {owner}")
    if source is None:
        src = sys.stdin.read()
    else:
        try:
            src = source.read_text(encoding="utf-8")
        except OSError as exc:
            raise CctError(f"cannot read {source}: {exc.strerror or exc}") from exc
    try:
        payload = json.loads(src)
    except json.JSONDecodeError as exc:
        raise CctError(f"turn file is not valid JSON: {exc}") from exc
    turns = payload if isinstance(payload, list) else [payload]
    if not turns or not all(isinstance(t, dict) for t in turns):
        raise CctError("give a turn object or a non-empty list of turn objects")
    # Check the whole list on a side-effect-free copy first, so a refused turn
    # records nothing.
    trial = copy.deepcopy(run)
    trial.dry = True
    for n, turn in enumerate(turns, 1):
        prefix = f"turn {n} of {len(turns)}: " if len(turns) > 1 else ""
        try:
            kind, data, rnd = check_turn(trial, turn, args.actor)
        except CctError as exc:
            raise CctError(f"{prefix}{exc}; nothing was recorded") from exc
        except (TypeError, AttributeError, KeyError, ValueError) as exc:
            raise CctError(f"{prefix}malformed turn ({type(exc).__name__}: {exc}); "
                           "nothing was recorded") from exc
        append(trial, args.actor, kind, data, rnd, args.at)
    for turn in turns:
        kind, data, rnd = check_turn(run, turn, args.actor)
        event = append(run, args.actor, kind, data, rnd, args.at)
        archive = run.dir / "turns" / f"{event['seq']:04d}-{args.actor}-{kind}.json"
        archive.write_text(json.dumps(turn, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(describe(event))
    if source and source.parent == run.dir / "turns" and source.name.endswith("-next.json"):
        source.unlink()
    print_next(run)
    if args.actor == "critic":
        # The tree was clean at the checkpoint, so a change now is the critic's.
        # The turn is already recorded; a checkout that cannot be read is not
        # a refusal.
        try:
            problem = worktree_problem(run.brief["repo"]["path"])
        except CctError as exc:
            problem = ""
            print(f"Warning: could not check the checkout after the critic's turn ({exc})")
        if problem:
            print("Signal: checkout_changed — the checkout changed during the critic's turn "
                  f"({problem}); restore it and remind the critic that it reads only")
    print_handoffs(run)


def describe(event: Dict[str, Any]) -> str:
    kind, data, rnd = event["type"], event["data"], event.get("round")
    head = f"Recorded #{event['seq']} {event['actor']} {kind}" + (f" ({rnd})" if rnd else "")
    if kind == "review":
        ids = [i["id"] for i in data["items"]]
        sev = {s: sum(1 for i in data["items"] if i["severity"] == s) for s in SEVERITIES}
        detail = ", ".join(f"{n} {s.replace('_', ' ')}" for s, n in sev.items() if n)
        return f"{head}: {span(ids)}" + (f" [{detail}]" if detail else " — no critiques")
    if kind in ("response", "final_call"):
        tally = {d: sum(1 for x in data["decisions"] if x["decision"] == d) for d in DECISIONS}
        return f"{head}: " + ", ".join(f"{n} {d}" for d, n in tally.items() if n)
    if kind == "rebuttal":
        tally = {p: sum(1 for x in data["positions"] if x["position"] == p) for p in POSITIONS}
        return f"{head}: " + ", ".join(f"{n} {p}" for p, n in tally.items() if n)
    if kind == "checkpoint":
        g = data["git"]
        warn = f" WARNING: {g['warning']}" if g.get("warning") else ""
        fixes = f", names {span(data['addresses'])}" if data.get("addresses") else ""
        return (f"{head}: {data['title']} — {g['commits']} commit(s), +{g['adds']} −{g['dels']}, "
                f"diff at {g['patch']}{fixes}{warn}")
    if kind == "pr":
        warn = f" WARNING: {data['warning']}" if data.get("warning") else ""
        return f"{head}: {data.get('url', 'update')} at {data['head_sha'][:10]}{warn}"
    if kind == "review_result":
        if not data["ran"]:
            return f"{head}: not run — {data['reason']}"
        sev = {s: sum(1 for f in data["findings"] if f["severity"] == s) for s in SEVERITIES}
        when = " (before the run)" if data.get("stage") == "before_run" else ""
        ids = [f["id"] for f in data["findings"]]
        return (f"{head}{when}: {data['verdict']}, " + ", ".join(f"{n} {s}" for s, n in sev.items())
                + (f"; findings {span(ids)}" if ids else ""))
    return head


def print_next(run: Run) -> None:
    exp = run.expectations()
    if not exp:
        print("Next: nothing; the run is closed.")
        return
    for e in exp:
        bits = [f"{e['actor']} {e['type']}"]
        if e.get("round"):
            bits.append(f"round {e['round']}")
        if e.get("items"):
            bits.append(f"items {span(e['items'])}")
        if e.get("why"):
            bits.append(e["why"])
        print("Next: " + " — ".join(bits))
    for s in run.signals():
        print(f"Signal: {s['signal']} — {s['detail']}")


def print_handoffs(run: Run) -> None:
    """Write the brief for each worker whose turn it is and print what to hand over."""
    for role in ("coder", "critic"):
        # Rewrite both, so a worker that is not up never finds a stale brief.
        path = write_brief(run, role)
        if any(e["actor"] == role for e in run.expectations()):
            print(f"Handoff for the {role} (pass it unchanged): {handoff(run, role, path)}")


def cmd_state(args: argparse.Namespace) -> None:
    run = Run(Path(args.run_dir))
    state = {
        "title": run.brief["title"],
        "events": len(run.events),
        "last": {k: run.events[-1][k] for k in ("seq", "ts", "actor", "type")},
        "checkpoints": len(run.checkpoints),
        "items": {s: len(run.items_where(lambda i, s=s: i["state"] == s))
                  for s in sorted({i["state"] for i in run.items.values()})},
        "limits": run.limits,
        "expect": run.expectations(),
        "signals": run.signals(),
        "closed": bool(run.closed),
    }
    regret = run.criteria_regret()
    if regret["has_checks"]:
        state["criteria_regret"] = {
            "regressed": [c["id"] for c in regret["regressed"]],
            "unsolved_gaps": [c["id"] for c in regret["unsolved_gaps"]],
            "mastered": [c["id"] for c in regret["mastered"]],
            "unchecked": [c["id"] for c in regret["unchecked"]],
            "layer1_failed": regret["layer1_failed"],
        }
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return
    print(f"{state['title']} — {state['events']} events, {state['checkpoints']} checkpoints")
    print("Items: " + (", ".join(f"{n} {s}" for s, n in state["items"].items()) or "none yet"))
    print_next(run)


OUTCOME_WORDS = {"accepted": "accepted", "partial": "partly accepted", "rejected": "rejected",
                 "withdrawn": "withdrawn by the critic"}


def item_line(item: Dict[str, Any], with_outcome: bool = True) -> str:
    sev = item["severity"].replace("_", " ")
    line = f"- **{item['id']}** [{sev} · {LENS_LABELS[item['lens']]} · {item['confidence']}] {item['title']}"
    if item.get("where"):
        line += f" (at `{item['where']}`)"
    extra = []
    if item.get("detail"):
        extra.append(item["detail"])
    if item.get("suggestion"):
        extra.append(f"Suggestion: {item['suggestion']}")
    if item.get("reraises"):
        extra.append(f"Raises {item['reraises']} again; new evidence: {item['new_evidence']}")
    if with_outcome and item.get("history"):
        first = next((h for h in item["history"] if h["kind"] == "response"), None)
        if first:
            extra.append(f"Coder: {first['decision']}"
                         + (f" — {first['rationale']}" if first.get("rationale") else ""))
        if item.get("rebuttal"):
            r = item["rebuttal"]
            extra.append(f"Critic's last word: {r['position']}"
                         + (f" — {r['argument']}" if r.get("argument") else ""))
            if r.get("amended_suggestion"):
                extra.append(f"Amended suggestion: {r['amended_suggestion']}")
        if item.get("final_rationale"):
            extra.append(f"Coder's final call: {item['decision']} — {item['final_rationale']}")
        if item.get("ruling"):
            extra.append(f"Lead ruling: {item['ruling']['decision']} — {item['ruling']['rationale']}")
    return line + "".join(f"\n  {x}" for x in extra)


def settled_line(item: Dict[str, Any]) -> str:
    by = " by the lead" if item.get("decided_by") == "lead" else ""
    return (f"- {item['id']} {OUTCOME_WORDS.get(item['state'], item['state'])}{by}: "
            f"{item['title']}")


def build_brief(run: Run, role: str) -> str:
    """Everything one worker needs for its next turn, as Markdown."""
    mine = [e for e in run.expectations() if e["actor"] == role]
    repo = run.brief["repo"]
    out = [f"# Turn brief for the {role}: {run.brief['title']}", "",
           f"- Run folder: `{run.dir}`",
           f"- Your role: `{run.dir / 'roles' / (role + '.md')}` and the protocol: "
           f"`{run.dir / 'roles' / 'protocol.md'}`",
           f"- Brief: `{run.dir / 'brief.md'}`",
           f"- Checkout: `{repo['path']}` on `{repo['branch']}`"
           + (" (read only for you)" if role == "critic" else ""), ""]
    if not mine:
        others = "; ".join(f"{e['actor']} {e['type']}" for e in run.expectations()) or "nothing"
        out += ["## Nothing is waiting for you", "", f"Waiting for: {others}."]
        return "\n".join(out) + "\n"
    out += ["## Do now", ""]
    if len(mine) > 1:
        out += ["Do one of these:", ""]
    for e in mine:
        out += turn_section(run, role, e)
    out += context_sections(run, role, mine)
    out += ["## Reply", "",
            f"Write your turn as JSON to `{run.dir / 'turns' / (role + '-next.json')}` "
            "(see the protocol for its fields) and reply with that path and one line "
            "saying what you did. Do not paste the JSON into your reply."]
    return "\n".join(out) + "\n"


def write_brief(run: Run, role: str) -> Path:
    path = run.dir / "turns" / f"{role}-brief.md"
    path.write_text(build_brief(run, role), encoding="utf-8")
    return path


TURN_WORDS = {"plan": "write the plan", "review": "review", "response": "decide on the critiques",
              "final_call": "make the final call", "rebuttal": "give your last word",
              "checkpoint": "build to the next checkpoint", "pr": "push to the pull request"}


def handoff(run: Run, role: str, path: Path) -> str:
    """The short message the lead passes on; the brief itself stays in the file."""
    mine = [e for e in run.expectations() if e["actor"] == role]
    what = " or ".join(dict.fromkeys(
        TURN_WORDS[e["type"]] + (f" ({round_label(e['round']).lower()})"
                                 if e["type"] == "review" else "") for e in mine))
    first = not any(e["actor"] == role for e in run.events)
    start = (f"Read your role `{run.dir / 'roles' / (role + '.md')}` and the protocol "
             f"`{run.dir / 'roles' / 'protocol.md'}` first. " if first else "")
    return (f"Your next turn in the coder-critic run is ready: {what}. {start}"
            f"Read the turn brief `{path}` and do what it says. Reply with the path of your "
            "turn file and one line.")


def cmd_turn(args: argparse.Namespace) -> None:
    run = Run(Path(args.run_dir))
    role = args.for_
    if args.full:
        print(build_brief(run, role), end="")
        return
    path = write_brief(run, role)
    if not any(e["actor"] == role for e in run.expectations()):
        others = "; ".join(f"{e['actor']} {e['type']}" for e in run.expectations()) or "nothing"
        print(f"Nothing is waiting for the {role}. Waiting for: {others}.")
        return
    print(f"Brief written: {path} ({path.stat().st_size / 1024:.1f} KB)")
    print(f"Handoff for the {role} (pass it unchanged): {handoff(run, role, path)}")


def turn_section(run: Run, role: str, e: Dict[str, Any]) -> List[str]:
    t = e["type"]
    if t == "plan":
        lines = ["Explore the checkout, then write the plan: the units (functions, classes, "
                 "modules) to create or change, why, and how the plan handles every lens. "
                 "Do not write code yet. Propose the checkpoints.", ""]
        return lines + findings_to_fix(run, role, full=True)
    if t == "review" and e["round"] == "plan":
        d = next(x for x in reversed(run.events) if x["type"] == "plan")["data"]
        return (["Review the coder's plan before any code is written.", ""] + plan_lines(run, d)
                + findings_to_fix(run, role, full=True))
    if t == "review":
        cp = run.checkpoints[-1]
        d, g = cp["data"], cp["data"]["git"]
        if e["round"].startswith("final"):
            what = "the final checkpoint; review the whole change as it will ship"
        elif e["round"].startswith("fix"):
            what = "the fix-round checkpoint"
        else:
            what = f"checkpoint {e['round']}"
        lines = [f"Review {what}: \"{d['title']}\".", "",
                 f"- Commits `{g['from'][:10]}..{g['head'][:10]}` ({g['commits']}), "
                 f"+{g['adds']} −{g['dels']} in {g['files']} file(s)",
                 f"- Diff: `{run.dir / g['patch']}`",
                 f"- Whole change so far: `git -C {repo_path(run)} diff "
                 f"{whole_start(run)[:10]}..{g['head'][:10]}`"
                 + (" (the whole pull request, its commits before this run included)"
                    if run.brief["repo"].get("pr_base_sha") else ""),
                 f"- Tests: {tests_text(d['tests'])}"]
        if d.get("notes"):
            lines.append(f"- Coder's notes: {d['notes']}")
        for dev in d.get("deviations", []):
            lines.append(f"- Deviation from plan: {dev}")
        if e["round"].startswith("fix"):
            lines += ["", "This round fixes these project-review findings:"] + fix_note_lines(run)
            lines += [finding_line(run.findings[f]) for f in fix_findings(run)]
        elif d.get("addresses"):
            lines += ["", "The coder says this checkpoint fixes these review findings. Check each "
                          "fix against the finding's scenario:"]
            lines += [finding_line(run.findings[f]) for f in d["addresses"]]
        return lines + [""]
    if t == "response":
        rnd = run.items[e["items"][0]]["round"]
        lines = ["Decide on each critique: accept, partial or reject, with your rationale for "
                 "partial or reject.", ""] + [item_line(run.items[i], False) for i in e["items"]] + [""]
        if rnd.startswith("cp"):
            lines += ["If you accept every blocking critique, record the response and keep "
                      "working to your next checkpoint in the same turn (a list of two turns). "
                      "If you reject or partly accept a blocking critique, stop after the "
                      "response: the critic gets a last word first.", ""]
        elif rnd != "plan":
            lines += ["If you change code for what you accept, record the response and then a "
                      "new checkpoint in the same turn; the critic reviews it before the pull "
                      "request. If you reject or partly accept a blocking critique, stop after "
                      "the response.", ""]
        return lines
    if t == "final_call":
        return (["The critic kept these after your decision. Make the final call on each, "
                 "with your rationale.", ""] + [item_line(run.items[i]) for i in e["items"]] + [""])
    if t == "rebuttal":
        return (["The coder did not fully accept these. Give your last word on each: withdraw, "
                 "maintain or amend (with an amended suggestion), with your argument. This is "
                 "your only rebuttal. A blocking critique you maintain or amend goes to the "
                 "lead; any other goes back to the coder.", ""]
                + [item_line(run.items[i]) for i in e["items"]] + [""])
    if t == "checkpoint":
        if e["round"].startswith("fix") and e.get("why", "").startswith("fix"):
            return (["Fix these project-review findings, commit, and record a checkpoint that "
                     "lists them in \"addresses\". Change nothing else.", ""]
                    + fix_note_lines(run) + [finding_line(run.findings[f]) for f in fix_findings(run)]
                    + [""])
        if e.get("why", "").startswith("only if"):
            return ["If you changed code since the critic's last review, commit it and record a "
                    "checkpoint so the critic reviews it.", ""]
        lines = ["Build to your next checkpoint: commit, run the relevant tests, and record a "
                 "checkpoint with what you did, the test counts and any deviation from the plan. "
                 "Mark the last checkpoint before the pull request with \"final\": true.", ""]
        return lines + findings_to_fix(run, role, full=False)
    if t == "pr":
        if e.get("update"):
            return ["Push the reviewed fix commits to the pull request branch and record a pr "
                    "turn with \"update\": true.", ""]
        existing = run.brief.get("pull_request")
        if existing:
            return [f"Pull request {pr_name(existing)} already exists. Push the branch to it "
                    "without force. Do not open another pull request, and leave its draft or "
                    "ready state as it is. Bring its description, base and labels up to date "
                    "where the brief asks for that, then record a pr turn with its URL"
                    + (" and number." if existing.get("number") else "."), ""]
        return ["Push the branch and open the pull request as a draft (unless the brief says "
                "otherwise); record a pr turn with its URL and number.", ""]
    return [t, ""]


def context_sections(run: Run, role: str, mine: List[Dict[str, Any]]) -> List[str]:
    """What a fresh worker needs besides the task: the plan, decisions, news."""
    out: List[str] = []
    asked = {i for e in mine for i in e.get("items", [])}
    settled = [i for i in run.items.values() if i["state"] in DONE and i["id"] not in asked]
    if role == "coder" and any(e["type"] in ("checkpoint", "pr") for e in mine):
        plan = next((x for x in reversed(run.events) if x["type"] == "plan"), None)
        if plan and any(e["type"] == "checkpoint" for e in mine):
            # The coder wrote the plan; point to it instead of repeating it every turn.
            d = plan["data"]
            full = d.get("plan_file") or f"turns/{plan['seq']:04d}-coder-plan.json"
            out += ["## The plan", "", f"Your plan is in `{run.dir / full}`.", "",
                    "Planned checkpoints:"] + [f"- {c}" for c in d["checkpoints"]] + [""]
            out += ["Recorded so far:"]
            out += [f"- {round_label(c['round'])}: {c['data']['title']}"
                    for c in run.checkpoints] or ["- none yet"]
            out.append("")
        last = run.last_review_items()
        to_apply = [run.items[i] for i in last if run.items[i]["state"] in ("accepted", "partial")]
        if to_apply:
            out += ["## Apply what was accepted in the last review", ""]
            out += [item_line(i) for i in to_apply] + [""]
            settled = [i for i in settled if i["id"] not in last]
    news_kinds = ("response", "final_call", "intervention") if role == "critic" \
        else ("review", "rebuttal", "intervention")
    seen = max([e["seq"] for e in run.events if e["actor"] == role] or [0])
    news = [e for e in run.events if e["seq"] > seen and e["type"] in news_kinds]
    if news:
        out += ["## Since your last turn", ""]
        for e in news:
            out += news_lines(e)
        out.append("")
    if settled and role == "critic":
        out += ["## Settled critiques (do not raise again without new evidence)", ""]
        out += [settled_line(i) for i in settled] + [""]
    elif settled:
        # The coder decided these itself; the count and the command are enough.
        out += ["## Settled critiques", "",
                f"{len(settled)} settled ({span([i['id'] for i in settled])}). Their text is in "
                f"the critic's review files in `{run.dir / 'turns'}`.", ""]
    regret = run.criteria_regret()
    if regret["has_checks"]:
        out += ["## Acceptance checklist status (paired regret)", ""]
        if regret["regressed"]:
            out += ["**Regressed (fix first — previously passed, now failing):**"]
            out += [f"- **{c['id']}** {c['text']} (latest: {c['evidence']})" for c in regret["regressed"]]
        if regret["unsolved_gaps"]:
            out += ["**Unsolved gaps:**"]
            out += [f"- **{c['id']}** {c['text']} (latest: {c['evidence']})" for c in regret["unsolved_gaps"]]
        if regret["mastered"]:
            out += ["**Mastered (pinned — do not regress):** "
                    + ", ".join(c["id"] for c in regret["mastered"])]
        if regret["unchecked"]:
            out += ["**Not yet checked:** " + ", ".join(c["id"] for c in regret["unchecked"])]
        out.append("")
    return out


def plan_lines(run: Run, d: Dict[str, Any], short: bool = False) -> List[str]:
    lines = [f"Summary: {d['summary']}", ""]
    if d.get("plan_file"):
        lines += [f"Full plan: `{run.dir / d['plan_file']}`", ""]
    lines += ["Units:"] + [f"- `{u['name']}` — {u['purpose']}" for u in d["units"]] + [""]
    if not short:
        lines += ["How the plan handles each lens:"]
        lines += [f"- {LENS_LABELS[k]}: {v}" for k, v in d["lenses"].items()] + [""]
    lines += ["Planned checkpoints:"] + [f"- {c}" for c in d["checkpoints"]] + [""]
    return lines


def findings_to_fix(run: Run, role: str, full: bool) -> List[str]:
    """The findings of a review that ran before this run, which the run is to fix."""
    prior = [f for f in run.findings.values() if f.get("stage") == "before_run"]
    if not prior:
        return []
    review = run.review_at("before_run") or {}
    todo = [f for f in prior if not f.get("addressed_in")]
    lines = ["## Review findings this run fixes", ""]
    if review.get("report_file"):
        lines += [f"The review's report: `{run.dir / review['report_file']}`.", ""]
    if full:
        lines += [finding_line(f) for f in prior] + [""]
    else:
        done = [f["id"] for f in prior if f.get("addressed_in")]
        lines += [f"No checkpoint has named these yet: {', '.join(f['id'] for f in todo) or 'none'}."
                  + (f" Named so far: {span(done)}." if done else ""), ""]
        lines += [f"- {f['id']} {f['title']}" for f in todo] + ([""] if todo else [])
    if role == "coder":
        lines += ["In each checkpoint turn, list the findings it fixes in \"addresses\" "
                  "(for example [\"F2\", \"F3\"]); the critic checks each fix against the "
                  "finding.", ""]
    return lines


def repo_path(run: Run) -> str:
    return run.brief["repo"]["path"]


def whole_start(run: Run) -> str:
    """Where the change that will ship starts: an existing pull request's own start, else the run's."""
    repo = run.brief["repo"]
    return repo.get("pr_base_sha") or repo["base_sha"]


def fix_note_lines(run: Run) -> List[str]:
    """The lead's note on the fix round, for both workers' briefs (nothing when it gave none)."""
    return [f"Lead's note on this round: {run.fix_note}", ""] if run.fix_note else []


def fix_findings(run: Run) -> List[str]:
    return [fid for fid, f in run.findings.items() if f.get("fix_round") == run.fix_rounds]


def tests_text(tests: Dict[str, Any]) -> str:
    if "not_run" in tests:
        return f"not run ({tests['not_run']})"
    text = f"{tests['passed']} passed, {tests['failed']} failed"
    if tests.get("command"):
        text += f" (`{tests['command']}`)"
    if tests.get("known_failures"):
        text += ". The coder says these also fail without the change: " + "; ".join(
            f"{k['test']} ({k['evidence']})" for k in tests["known_failures"])
    return text


def finding_line(f: Dict[str, Any]) -> str:
    ref = f" ({f['ref']})" if f.get("ref") else ""
    line = f"- **{f['id']}**{ref} [{f['severity'].replace('_', ' ')} · {f['confidence']}] {f['title']}"
    if f.get("where"):
        line += f" (at `{f['where']}`)"
    for key in ("scenario", "direction"):
        if f.get(key):
            line += f"\n  {key.capitalize()}: {f[key]}"
    return line


def news_lines(e: Dict[str, Any]) -> List[str]:
    d = e["data"]
    if e["type"] in ("response", "final_call"):
        word = "Coder" if e["type"] == "response" else "Coder's final call"
        return [f"- {word} on {x['item']}: {x['decision']}"
                + (f" — {x['rationale']}" if x.get("rationale") else "") for x in d["decisions"]]
    if e["type"] == "rebuttal":
        return [f"- Critic's last word on {p['item']}: {p['position']}"
                + (f" — {p['argument']}" if p.get("argument") else "")
                + (f" Amended: {p['amended_suggestion']}" if p.get("amended_suggestion") else "")
                for p in d["positions"]]
    if e["type"] == "intervention":
        lines = [f"- Lead stepped in ({d['reason'].replace('_', ' ')}): {d['summary']}"]
        lines += [f"  Ruling on {r['item']}: {r['decision']} — {r['rationale']}" for r in d["rulings"]]
        lines += [f"  - {a}" for a in d.get("actions", [])]
        if "waive_tests" in d:
            lines.append("  - Checkpoints may go without a test run: the lead says there is nothing "
                         "to test" if d["waive_tests"] else
                         "  - The test waiver is withdrawn: run the tests again")
        return lines
    if e["type"] == "review":
        ids = [i["id"] for i in d["items"]]
        return [f"- Critic's review of {e['round']}: {d['summary']}"
                + (f" (critiques {span(ids)})" if ids else " (no critiques)")]
    return []


def cmd_show(args: argparse.Namespace) -> None:
    run = Run(Path(args.run_dir))
    if args.item:
        item = run.items.get(args.item)
        if not item:
            raise CctError(f"no item {args.item}")
        print(item_line(item))
        print(f"  State: {item['state']} (raised in {item['round']})")
    elif args.event is not None:
        event = next((e for e in run.events if e["seq"] == args.event), None)
        if not event:
            raise CctError(f"no event #{args.event}")
        print(json.dumps(event, indent=2, ensure_ascii=False))
    else:
        for item in run.items.values():
            print(f"{item['id']} {item['round']:<8} {item['severity']:<10} {item['state']:<20} {item['title']}")


# -------------------------------------------------------------------- verify

def run_check(command: str, cwd: str, timeout: float) -> Dict[str, Any]:
    """Run one acceptance check in its own process group; exit code 0 is a pass."""
    shell = shutil.which("bash") or "/bin/sh"
    started = time.monotonic()
    timed_out = False
    # A file, not a pipe: a process the check leaves behind cannot block the read.
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen([shell, "-c", command], cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            # Also after a normal exit: servers the check started must not outlive it.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        out.seek(max(0, out.seek(0, os.SEEK_END) - 4 * OUTPUT_TAIL))
        tail = out.read().decode("utf-8", errors="replace").strip()[-OUTPUT_TAIL:]
    return {"command": command, "exit_code": None if timed_out else proc.returncode,
            "timed_out": timed_out, "seconds": round(time.monotonic() - started, 1),
            "output_tail": tail}


def cmd_verify(args: argparse.Namespace) -> int:
    """Run the brief's check commands at the last checkpoint and record what they did."""
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise CctError("verify: --timeout must be a positive number of seconds")
    run = Run(Path(args.run_dir))
    if run.closed:
        raise CctError("the run is closed")
    checks = {c["id"]: c["check"] for c in run.brief["acceptance_criteria"] if c.get("check")}
    if not checks:
        raise CctError("verify: no acceptance criterion in the brief has a 'check' command")
    unknown = [i for i in args.only or [] if i not in checks]
    if unknown:
        raise CctError(f"verify: {', '.join(unknown)} is not a criterion with a 'check' command; "
                       f"those are {', '.join(checks)}")
    wanted = {i: c for i, c in checks.items() if not args.only or i in args.only}
    repo = repo_path(run)

    def head_problem(state: Run) -> str:
        head = state.reviewed_head()
        if not head:
            return "record a checkpoint first"
        if git(repo, "rev-parse", "HEAD") != head:
            return "HEAD is not the last checkpoint; record a checkpoint for it first"
        return ""

    problem = head_problem(run) or worktree_problem(repo)
    if problem:
        raise CctError(f"verify: {problem}")
    head = run.reviewed_head()
    results: Dict[str, Dict[str, Any]] = {}
    for command in dict.fromkeys(wanted.values()):
        ids = [i for i, c in wanted.items() if c == command]
        print(f"Running {span(ids)}: {command}", flush=True)
        res = results[command] = run_check(command, repo, args.timeout)
        res["criteria"] = ids
        how = (f"timed out after {args.timeout:g} s" if res["timed_out"]
               else f"exit code {res['exit_code']} in {res['seconds']} s")
        res["passed"] = res["exit_code"] == 0
        res["evidence"] = f"cct.py verify at {head[:10]}: {how}"
        print(f"  {'passed' if res['passed'] else 'FAILED'}: {how}", flush=True)
        if not res["passed"] and res["output_tail"]:
            print("  " + res["output_tail"].replace("\n", "\n  "), flush=True)
    # The checks can take long; a turn may have been recorded meanwhile.
    run = Run(run.dir)
    problem = "the run was closed" if run.closed else head_problem(run)
    if problem or run.reviewed_head() != head:
        raise CctError(f"verify: the checkout or the run moved on while the checks ran"
                       f"{f' ({problem})' if problem else ''}; nothing was recorded, run it again")
    append(run, "lead", "verify", {
        "head": head,
        "criteria_checks": [{"id": i, "passed": results[c]["passed"], "evidence": results[c]["evidence"]}
                            for i, c in wanted.items()],
        "runs": [{k: v for k, v in r.items() if k not in ("passed", "evidence")}
                 for r in results.values()]})
    problem = worktree_problem(repo)
    if problem:
        print(f"Warning: the checks changed the checkout ({problem}); restore it before the next turn")
    print_next(run)
    print_handoffs(run)
    return 0 if all(r["passed"] for r in results.values()) else 1


# ---------------------------------------------------------------------- tidy

LIST_LIMIT = 20  # paths shown of what tidy leaves in place


def cmd_tidy(args: argparse.Namespace) -> None:
    """Remove a merged run's working files; keep stats.json and the rendered reports.

    Every check runs before the first removal, so a refusal removes nothing.
    With --worktree the coder's worktree and local branch go first, the run's
    files next and the ledger last, so a tidy that stops can be run again.
    """
    run = tidy_run(Path(args.run_dir), args.merged)
    target = worktree_target(run) if args.worktree else None
    remove, keep, other = tidy_targets(run)
    if target:
        remove_worktree(target)
        print(f"Removed the worktree {target['top']} and the local branch {target['branch']}; "
              "the remote branch is untouched.")
    removed, left, failure = remove_run_files(run, remove)
    print(f"Removed {len(removed)} file(s) from {run.dir}:")
    for rel in removed:
        print(f"  {rel}")
    if failure:
        if os.path.lexists(run.dir / LEDGER):
            raise CctError(f"{failure}; the files listed above were removed. Fix this and run "
                           "tidy again to finish: the ledger is still in place")
        raise CctError(f"{failure}; the files listed above were removed, the ledger too, so tidy "
                       "cannot run again: remove what is left by hand after checking it")
    print("Kept the report: " + (", ".join(keep) or "nothing"))
    other += left
    if other:
        print(f"Left in place, not written by cct.py ({len(other)}):")
        for rel in other[:LIST_LIMIT]:
            print(f"  {rel}")
        if len(other) > LIST_LIMIT:
            print(f"  and {len(other) - LIST_LIMIT} more")


def tidy_run(run_dir: Path, merged: bool) -> Run:
    """The run to tidy, or a refusal that says why it may not be tidied."""
    run_dir = run_dir.resolve()
    ledger = run_dir / LEDGER
    if not os.path.lexists(ledger) or not stat.S_ISREG(os.lstat(ledger).st_mode):
        raise CctError(f"{run_dir} is not a run folder (no {LEDGER}, or it was tidied already); "
                       "nothing was removed")
    try:
        run = Run(run_dir)
    except CctError as exc:
        raise CctError(f"{exc}; nothing was removed") from exc
    if not run.closed:
        why = "the run is not closed; clean up only a closed run whose pull request is merged"
    elif not merged:
        why = ("confirm that the pull request is merged, then add --merged: cct.py cannot check "
               "the merge, and it never cleans up an unmerged run")
    elif run.closed["outcome"] == "abandoned":
        why = "the run was closed as abandoned; leave an abandoned run as it is"
    elif not run.pr:
        why = "the run recorded no pull request, so nothing of it was merged"
    else:
        why = stats_problem(run)
    if why:
        raise CctError(f"{why}; nothing was removed")
    return run


def stats_problem(run: Run) -> str:
    """Why the run folder's stats.json cannot stand in for the ledger, or an empty string."""
    path = run.dir / "stats.json"
    again = f"run 'cct.py stats {run.dir}' first, so the report can be rendered after tidy"
    if not os.path.lexists(path) or not stat.S_ISREG(os.lstat(path).st_mode):
        return f"the run folder has no stats.json; {again}"
    try:
        written = json.loads(path.read_text(encoding="utf-8"))["run"]
        mark = (written["events"], written["started_at"], written["ended_at"])
    except (ValueError, KeyError, TypeError):
        return f"stats.json is not the statistics cct.py writes; {again}"
    # compute_stats copies these from the ledger: they name the run and its last turn.
    if mark != (len(run.events), run.events[0]["ts"], run.events[-1]["ts"]):
        return (f"stats.json does not match the ledger: it is from another run, or was written "
                f"before the run closed; {again}")
    return ""


def tidy_targets(run: Run) -> Tuple[List[str], List[str], List[str]]:
    """Sort the run folder's files: remove, keep (the report) and other.

    Only regular files whose names cct.py or the protocol gave them are
    removed; the names come from the ledger, not from patterns. Nothing is
    followed through a link: a link is "other", and so is a linked folder.
    """
    names = {"brief.md", LEDGER}
    names.update(f"roles/{n}" for n in ROLE_FILES)
    names.update(f"turns/{r}-brief.md" for r in ("coder", "critic"))
    names.update(f"turns/{r}-next.json" for r in ("coder", "critic", "lead"))
    for e in run.events[1:]:
        names.add(f"turns/{e['seq']:04d}-{e['actor']}-{e['type']}.json")
        if e["type"] == "checkpoint":
            names.add(e["data"]["git"]["patch"])
        if e["type"] == "plan" and e["data"].get("plan_file"):
            names.add(e["data"]["plan_file"])
    names.difference_update(REPORT_FILES)
    remove, keep, other = [], [], []
    unreadable: List[OSError] = []
    for top, dirs, files in os.walk(run.dir, onerror=unreadable.append):
        here = Path(top)
        for d in sorted(dirs):
            if (here / d).is_symlink():
                other.append(f"{(here / d).relative_to(run.dir).as_posix()}/ (a link, not followed)")
        dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink())
        for f in sorted(files):
            rel = (here / f).relative_to(run.dir).as_posix()
            regular = stat.S_ISREG(os.lstat(here / f).st_mode)
            if regular and rel in names:
                remove.append(rel)
            elif regular and rel in REPORT_FILES:
                keep.append(rel)
            else:
                other.append(rel + ("" if regular else " (a link or special file, not followed)"))
    if unreadable:
        raise CctError(f"cannot read {unreadable[0].filename} ({unreadable[0].strerror}), so tidy "
                       "cannot see what is in it; nothing was removed")
    remove.sort(key=lambda rel: rel == LEDGER)  # the ledger last: a stopped tidy can be finished
    keep.sort(key=REPORT_FILES.index)
    return remove, keep, other


def remove_run_files(run: Run, remove: List[str]) -> Tuple[List[str], List[str], str]:
    """Remove each file only if its path has no link on it, then the emptied folders, then
    the ledger, so that a tidy that stops before the end leaves a ledger to run it again.

    Stops at the first file or folder it cannot remove and says which, so the
    caller can report what was removed before it.
    """
    removed: List[str] = []
    left: List[str] = []

    def unlink(rel: str) -> str:
        path = run.dir / rel
        try:
            if path.resolve() != path or not stat.S_ISREG(os.lstat(path).st_mode):
                left.append(f"{rel} (changed into a link, not removed)")
                return ""
            path.unlink()
        except FileNotFoundError:
            return ""
        except OSError as exc:
            return f"could not remove {rel} ({exc.strerror or exc})"
        removed.append(rel)
        return ""

    for rel in remove:
        if rel != LEDGER:
            failure = unlink(rel)
            if failure:
                return removed, left, failure
    for sub in ("turns", "diffs", "roles"):
        path = run.dir / sub
        try:
            if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                path.rmdir()
        except OSError as exc:
            return removed, left, f"could not remove the empty folder {sub}/ ({exc.strerror or exc})"
    return removed, left, unlink(LEDGER) if LEDGER in remove else ""


def worktree_target(run: Run) -> Dict[str, str]:
    """The coder's linked worktree and work branch, checked before anything is removed.

    Refuses unless the worktree is clean, at the head the last pr turn
    recorded, on the work branch, and that branch is merged where 'git branch
    -d' looks (its upstream, or the main checkout's HEAD when the upstream is
    gone), so neither removal ever needs force.
    """
    repo = run.brief["repo"]
    branch, head = repo["branch"], run.pr["head_sha"]

    def refuse(why: str) -> CctError:
        return CctError(f"--worktree: {why}; nothing was removed")

    finish = (f"if the local branch {branch} remains, delete it with 'git branch -d {branch}' in "
              "the main checkout after checking it, then run tidy without --worktree")
    if not Path(repo["path"]).is_dir():
        raise refuse(f"the checkout {repo['path']} is gone; {finish}")
    top = git(repo["path"], "rev-parse", "--show-toplevel", check=False)
    if not top:
        raise refuse(f"{repo['path']} is no longer a git checkout, as after a worktree removal that "
                     f"stopped part-way: remove what is left of it after checking it; {finish}")
    top_path = Path(top).resolve()
    if run.dir == top_path or top_path in run.dir.parents:
        raise refuse("the run folder is inside the checkout")
    entries = worktree_entries(top)
    main = entries[0]["worktree"] if entries else ""
    if not main or Path(main).resolve() == top_path:
        raise refuse(f"{top} is the repository's main checkout; tidy removes only a linked worktree")
    this = next((e for e in entries if Path(e["worktree"]).resolve() == top_path), {})
    ref = f"refs/heads/{branch}"
    if "locked" in this:
        raise refuse(f"the worktree {top} is locked")
    if git(top, "status", "--porcelain", "--untracked-files=no"):
        raise refuse(f"the worktree {top} has uncommitted changes")
    untracked = git(top, "ls-files", "--others", "--exclude-standard").splitlines()
    if untracked:
        raise refuse(f"the worktree {top} has untracked files ({', '.join(untracked[:5])})")
    now = git(top, "rev-parse", "HEAD")
    if now != head:
        raise refuse(f"its HEAD is {now[:10]}, but the last pr turn recorded {head[:10]}")
    if this.get("branch") != ref:
        raise refuse(f"it is on {this.get('branch') or 'a detached HEAD'}, not on {ref}")
    if any(e is not this and e.get("branch") == ref for e in entries):
        raise refuse(f"{branch} is also checked out in another worktree")
    upstream = git(top, "rev-parse", "--verify", "--quiet", f"{branch}@{{upstream}}", check=False)
    against = upstream or git(main, "rev-parse", "HEAD")
    merged = subprocess.run(["git", "-C", top, "merge-base", "--is-ancestor", head, against],
                            capture_output=True, check=False).returncode == 0
    if not merged:
        by_hand = ("check that the pull request is merged, then remove the worktree and branch "
                   "yourself and run tidy without --worktree")
        if upstream:
            where = git(top, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}")
            advice = (f"If the pull request was merged with a merge commit, fetch first ('git -C "
                      f"{main} fetch') and run tidy again. After a squash or rebase merge, {by_hand}")
        else:
            on = entries[0].get("branch", "").replace("refs/heads/", "")
            base = repo["base"][len("origin/"):] if repo["base"].startswith("origin/") else repo["base"]
            where = f"the main checkout's HEAD ({on or 'a detached HEAD'} in {main})"
            if on == base:
                advice = (f"If the pull request was merged with a merge commit, update {on} there "
                          f"first ('git -C {main} pull --ff-only', when it has no changes) and run "
                          f"tidy again. After a squash or rebase merge, {by_hand}")
            else:
                advice = (f"The main checkout is not on the base branch {base}, and tidy does not "
                          f"switch or update it: {by_hand}")
        raise refuse(f"git would not delete {branch} without force: it is not merged into {where}. "
                     + advice)
    return {"top": top, "main": main, "branch": branch}


def worktree_entries(path: str) -> List[Dict[str, str]]:
    """'git worktree list --porcelain' as a list of records; the main checkout comes first."""
    entries: List[Dict[str, str]] = []
    for line in git(path, "worktree", "list", "--porcelain").splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            entries.append({"worktree": value})
        elif key and entries:
            entries[-1][key] = value
    return entries


def remove_worktree(target: Dict[str, str]) -> None:
    """Remove the worktree, then the local branch, never with force."""
    try:
        git(target["main"], "worktree", "remove", "--", target["top"])
    except CctError as exc:
        still = any(Path(e["worktree"]).resolve() == Path(target["top"]).resolve()
                    for e in worktree_entries(target["main"]))
        if still:  # git refused before it removed anything
            raise CctError(f"--worktree: {exc}; nothing was removed") from exc
        raise CctError(f"--worktree: git removed part of the worktree {target['top']} and stopped "
                       f"({exc}). Remove what is left of it after checking it, delete the branch "
                       f"with 'git -C {target['main']} branch -d {target['branch']}', then run "
                       "tidy again without --worktree; the run's files were not touched") from exc
    try:
        git(target["main"], "branch", "-d", "--", target["branch"])
    except CctError as exc:
        raise CctError(f"--worktree: removed the worktree {target['top']}, but {exc}; the run's "
                       "files were not touched: run tidy again without --worktree") from exc


# --------------------------------------------------------------------- stats

def cmd_stats(args: argparse.Namespace) -> None:
    run = Run(Path(args.run_dir))
    stats = compute_stats(run)
    out = Path(args.out) if args.out else run.dir / "stats.json"
    out.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out}")
    for warning in stats["warnings"]:
        print(f"Warning: {warning}")


def compute_stats(run: Run) -> Dict[str, Any]:
    brief, events = run.brief, run.events
    t0, t_end = events[0]["ts"], events[-1]["ts"]
    rel = lambda ts: minutes_between(t0, ts)  # noqa: E731
    warnings: List[str] = []
    repo = brief["repo"]
    head = (run.pr or {}).get("head_sha") or git(
        repo["path"], "rev-parse", "--verify", "--quiet",
        f"refs/heads/{repo['branch']}^{{commit}}", check=False
    )
    if not head and not repo["branch"].startswith("-"):
        head = git(repo["path"], "rev-parse", "--verify", "--quiet", repo["branch"], check=False)
    files: List[Dict[str, Any]] = []
    commits = 0
    if head:
        files = numstat(repo["path"], f"{repo['base_sha']}...{head}")
        commits = int(git(repo["path"], "rev-list", "--count", f"{repo['base_sha']}..{head}") or 0)
        reviewed = run.reviewed_head()
        if reviewed and reviewed != head:
            extra = git(repo["path"], "rev-list", "--count", f"{reviewed}..{head}", check=False)
            warnings.append(f"{extra or 'some'} commit(s) on the branch came after the critic's last review")
        elif not reviewed and commits:
            warnings.append("the critic reviewed none of the branch's commits")
    else:
        warnings.append("the work branch was not found, so the diff is empty")
    by_kind: Dict[str, Dict[str, int]] = {}
    for f in files:
        k = by_kind.setdefault(f["kind"], {"adds": 0, "dels": 0, "files": 0})
        k["adds"] += f["adds"]
        k["dels"] += f["dels"]
        k["files"] += 1

    items = list(run.items.values())
    final_of = lambda i: i["state"] if i["state"] in DONE else "open"  # noqa: E731
    by_decision = {k: 0 for k in ("accepted", "partial", "rejected", "withdrawn", "open")}
    by_severity = {s: 0 for s in SEVERITIES}
    lenses = CORE_LENSES + [l for l in EXTRA_LENSES if l in brief.get("extra_lenses", [])
                            or any(i["lens"] == l for i in items)]
    by_lens = {l: {k: 0 for k in by_decision} for l in lenses}
    for i in items:
        by_decision[final_of(i)] += 1
        by_severity[i["severity"]] += 1
        by_lens[i["lens"]][final_of(i)] += 1
    if by_decision["open"]:
        warnings.append(f"{by_decision['open']} critique(s) were never settled")

    rounds_out = []
    for rnd in run.rounds:
        evs = [e for e in events if e["seq"] in rnd["events"]]
        cp = next((e for e in evs if e["type"] == "checkpoint"), None)
        plan = next((e for e in evs if e["type"] == "plan"), None)
        review = next((e for e in evs if e["type"] == "review"), None)
        prev_ts = next(e["ts"] for e in reversed(events) if e["seq"] < evs[0]["seq"])
        coder = None
        if plan:
            coder = {"kind": "plan", "summary": plan["data"]["summary"],
                     "units": [u["name"] for u in plan["data"]["units"]],
                     "checkpoints": plan["data"]["checkpoints"]}
        elif cp:
            coder = {"kind": "checkpoint", "title": cp["data"]["title"], "notes": cp["data"]["notes"],
                     "tests": cp["data"]["tests"], "deviations": cp["data"]["deviations"],
                     "addresses": cp["data"].get("addresses", []), "git": cp["data"]["git"]}
        rounds_out.append({
            "key": rnd["key"], "label": round_label(rnd["key"]),
            "start_min": rel(prev_ts), "end_min": rel(evs[-1]["ts"]),
            "coder": coder,
            "critic": {"summary": review["data"]["summary"], "items": rnd["items"]} if review else None,
            "rebuttals": sum(1 for e in evs if e["type"] == "rebuttal"),
            "interventions": [e["seq"] for e in evs if e["type"] == "intervention"],
        })

    item_list = []
    for i in items:
        entry = {k: i.get(k) for k in ("id", "round", "lens", "severity", "confidence", "title",
                                       "detail", "where", "suggestion", "rationale",
                                       "final_rationale", "reraises", "rebuttal", "ruling",
                                       "decided_by")}
        first = next((h for h in i["history"] if h["kind"] == "response"), None)
        entry["first_decision"] = first["decision"] if first else None
        entry["outcome"] = final_of(i)
        entry["matched_by_review"] = [f["id"] for f in run.findings.values()
                                      if f.get("matches_item") == i["id"]
                                      and f.get("stage") != "before_run"]
        entry["relates_to_findings"] = [f["id"] for f in run.findings.values()
                                        if f.get("matches_item") == i["id"]
                                        and f.get("stage") == "before_run"]
        item_list.append(entry)

    spans, marks = timeline(run, rel)
    last_cp = run.checkpoints[-1]["data"]["tests"] if run.checkpoints else None
    findings = [{k: v for k, v in f.items() if k not in ("update_seq", "rechecked")}
                for f in run.findings.values()]
    reviews_out = []
    for r in run.reviews:
        mine = [f for f in findings if f["stage"] == r["stage"]]
        reviews_out.append({
            **{k: v for k, v in r.items() if k not in ("findings", "seq")},
            "at_min": rel(next(e["ts"] for e in events if e["seq"] == r["seq"])),
            "findings": [f["id"] for f in mine],
            "by_severity": {s: sum(1 for f in mine if f["severity"] == s) for s in SEVERITIES},
            "by_status": {st: sum(1 for f in mine if f["status"] == st) for st in FINDING_STATUS},
        })
    if not run.reviews:
        warnings.append("project review has not been recorded")
    for r in run.reviews:
        if not r["ran"]:
            warnings.append(f"project review did not run: {r['reason']}")
    if run.undecided():
        warnings.append(f"finding(s) {', '.join(run.undecided())} have no follow-up recorded")
    if run.not_rechecked():
        warnings.append(f"finding(s) {span(run.not_rechecked())} from the earlier review were not "
                        "re-checked at the pull request's head")
    criteria = {c["id"]: c for c in (run.acceptance or {}).get("criteria", [])}
    acceptance = [{**c, **({k: criteria[c["id"]][k] for k in ("status", "evidence")}
                           if c["id"] in criteria else {"status": "unverified", "evidence": ""})}
                  for c in brief["acceptance_criteria"]]
    if not run.acceptance:
        warnings.append("acceptance criteria were not checked")

    regret = run.criteria_regret()
    if regret["regressed"]:
        warnings.append(f"criterion regression unresolved: {span([c['id'] for c in regret['regressed']])}")
    if regret["layer1_failed"]:
        warnings.append(f"deterministic check(s) failed at latest checkpoint: {span(regret['layer1_failed'])}")
    stats_out = {
        "schema": SCHEMA,
        "generated_at": now_iso(),
        "run": {
            "title": brief["title"], "outcome": brief["outcome"],
            "context": brief.get("context") or {}, "non_goals": brief.get("non_goals", []),
            "repo": {k: repo.get(k) for k in ("name", "base", "branch", "base_sha")},
            "head_sha": head or None, "pr": run.pr, "status": (run.closed or {}).get("outcome", "in_progress"),
            "close_note": (run.closed or {}).get("note", ""),
            "started_at": t0, "ended_at": t_end, "elapsed_min": rel(t_end),
            "workers": brief["workers"], "events": len(events), "limits": run.limits,
        },
        "narrative": run.narrative or {"summary": "", "next_steps": []},
        "acceptance": acceptance,
        "counts": {
            "critic_turns": sum(1 for e in events if e["type"] in ("review", "rebuttal")),
            "reviews": sum(1 for e in events if e["type"] == "review"),
            "rebuttals": sum(1 for e in events if e["type"] == "rebuttal"),
            "checkpoints": len(run.checkpoints),
            "worker_turns": sum(1 for e in events if e["actor"] in ("coder", "critic")),
            "interventions": len(run.interventions),
            "fix_rounds": run.fix_rounds,
            "findings": len(findings),
            "findings_matched": sum(1 for f in findings if f.get("matches_item")),
            "criteria_regressed": len(regret["regressed"]),
        },
        "items": {
            "total": len(items), "by_decision": by_decision, "by_severity": by_severity,
            "by_lens": by_lens,
            "accepted_share": round(by_decision["accepted"] / len(items), 3) if items else None,
            "reraised": sum(1 for i in items if i.get("reraises")),
            "lead_rulings": sum(1 for i in items if i.get("decided_by") == "lead"),
        },
        "rounds": rounds_out,
        "item_list": item_list,
        "interventions": [{"seq": e["seq"], "at_min": rel(e["ts"]), "round": e.get("round"),
                           **e["data"]} for e in run.interventions],
        "timeline": {"total_min": rel(t_end), "spans": spans, "marks": marks,
                     "phases": phase_bands(run, rel)},
        "diff": {
            "adds": sum(f["adds"] for f in files), "dels": sum(f["dels"] for f in files),
            "files": len(files), "commits": commits, "by_kind": by_kind,
            "files_list": sorted(files, key=lambda f: -(f["adds"] + f["dels"])),
        },
        "tests": ({**last_cp, "reported_by": "coder"} if last_cp else None),
        "reviews": reviews_out,
        "findings": findings,
        "warnings": warnings,
    }
    if brief.get("competing_plans"):
        held = {g["id"]: g for g in (run.acceptance or {}).get("plan_gains", [])}
        plans = dict(brief["competing_plans"])
        if "gains" in plans:
            plans["gains"] = [{**g, "held": held.get(g["id"], {}).get("held"),
                               "held_evidence": held.get(g["id"], {}).get("evidence", "")}
                              for g in plans["gains"]]
        stats_out["competing_plans"] = plans
    if regret["has_checks"]:
        stats_out["criteria_regret"] = {
            "regressed": [c["id"] for c in regret["regressed"]],
            "unsolved_gaps": [c["id"] for c in regret["unsolved_gaps"]],
            "mastered": [c["id"] for c in regret["mastered"]],
            "unchecked": [c["id"] for c in regret["unchecked"]],
            "layer1_failed": regret["layer1_failed"],
        }
    return stats_out


def trial_runs(roots: Sequence[str]) -> List[Dict[str, Any]]:
    """The stats of every run below the given folders that took part in the draw."""
    found: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for root in roots:
        if not Path(root).is_dir():
            raise CctError(f"{root} is not a folder")
        for path in sorted(Path(root).rglob("stats.json")):
            try:
                s = json.loads(path.read_text(encoding="utf-8"))
                arm = s["competing_plans"]["arm"]
                key = (s["run"]["title"], s["run"]["started_at"], str(s["run"]["repo"].get("branch")))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue  # another tool's file, or a run from before the trial
            # A copied run folder counts once, with its latest statistics.
            if arm in ("drawn", "not_drawn") and (
                    key not in found or s["generated_at"] > found[key]["generated_at"]):
                found[key] = s
    return list(found.values())


def added_signal(s: Dict[str, Any]) -> bool:
    """The second plan exposed a defect in the usual one that a review of the
    usual plan alone missed, and the final code has the better answer."""
    return any(g["kind"] == "defect" and not g["review_found"] and g.get("held")
               for g in s["competing_plans"].get("gains", []))


def trial_verdict(runs: int, hits: int) -> str:
    if runs < TRIAL_MIN_RUNS:
        return f"too early: {runs} of {TRIAL_MIN_RUNS} drawn runs with two plans are closed"
    if hits / runs >= TRIAL_KEEP_SHARE:
        return "adds signal: propose keeping it, or drawing more runs"
    if hits / runs <= TRIAL_STOP_SHARE or runs >= TRIAL_MAX_RUNS:
        return "does not add enough signal: propose removing it"
    return f"undecided: look again at {TRIAL_MAX_RUNS} drawn runs"


def cmd_experiment(args: argparse.Namespace) -> None:
    """Compare drawn runs with the rest, and count what the second plans added."""
    runs = trial_runs(args.dirs)
    closed = [s for s in runs if s["run"]["status"] not in ("in_progress", "abandoned")]
    drawn = [s for s in closed if s["competing_plans"]["arm"] == "drawn"]
    rest = [s for s in closed if s["competing_plans"]["arm"] == "not_drawn"]
    planned = [s for s in drawn if "skipped" not in s["competing_plans"]]
    print(f"Competing plans trial: {len(closed)} closed run(s), {len(drawn)} drawn, {len(rest)} not "
          f"drawn; {len(runs) - len(closed)} open or abandoned run(s) left out")
    for s in drawn:
        if "skipped" in s["competing_plans"]:
            print(f"  Skipped: {s['run']['title']}: {s['competing_plans']['skipped']}")
    hits = [s for s in planned if added_signal(s)]
    if planned:
        plans = [s["competing_plans"] for s in planned]
        print(f"Drawn runs with two plans: {len(planned)}")
        print(f"  the other plan was chosen: {sum(p['chosen'] != p['usual'] for p in plans)}")
        print(f"  the other plan added something: {sum(bool(p['gains']) for p in plans)}")
        print("  it exposed a defect the plan review missed, and the fix held: "
              f"{len(hits)} ({100 * len(hits) / len(planned):.0f}%)")
        print(f"  median planning time: {statistics.median(p['minutes'] for p in plans):.0f} min")
    print(f"Verdict: {trial_verdict(len(planned), len(hits))}")
    if not drawn or not rest:
        return

    def upheld(s: Dict[str, Any], plan: bool) -> int:
        return sum(1 for i in s["item_list"] if i["severity"] == "blocking"
                   and i["outcome"] in ("accepted", "partial") and (i["round"] == "plan") == plan)

    def minutes(s: Dict[str, Any]) -> float:
        return s["run"]["elapsed_min"] + s["competing_plans"].get("minutes", 0)

    rows = [
        ("blocking critiques upheld, plan", statistics.mean, lambda s: upheld(s, True)),
        ("blocking critiques upheld, later", statistics.mean, lambda s: upheld(s, False)),
        ("blocking review findings", statistics.mean, lambda s: sum(
            1 for f in s["findings"] if f["severity"] == "blocking" and f["stage"] == "after_pr")),
        ("minutes, planning included", statistics.median, minutes),
        ("lines changed", statistics.median, lambda s: s["diff"]["adds"] + s["diff"]["dels"]),
    ]
    print(f"{'Per run (mean; median for the last two)':<42}{'drawn':>10}{'not drawn':>12}")
    for label, average, value in rows:
        a, b = average([value(s) for s in drawn]), average([value(s) for s in rest])
        print(f"{label:<42}{a:>10.1f}{b:>12.1f}")
    print("Runs differ so much that this table cannot settle the question with fewer than about 70 "
          "drawn runs. Read it for harm, not as proof of a gain.")


SPAN_WORDS = {"plan": "plan", "review": "review", "response": "response",
              "final_call": "final call", "rebuttal": "last word", "checkpoint": "checkpoint",
              "pr": "pull request", "intervention": "intervention", "review_result": "project review",
              "fix_request": "fix request", "finding_update": "re-check and follow-ups",
              "acceptance": "acceptance check", "narrative": "summary", "close": "close"}


def timeline(run: Run, rel) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Credit the time before each recorded turn to whoever produced it.

    The review lane is the project review itself. Re-checking findings and
    filing follow-ups is the lead's work, and so is everything else it records.
    A review from before the run took none of the run's time.
    """
    spans: List[Dict[str, Any]] = []
    marks: List[Dict[str, Any]] = []
    prev = run.events[0]["ts"]
    for e in run.events[1:]:
        before_run = e["type"] == "review_result" and e["data"].get("stage") == "before_run"
        if e["type"] in ("note", "limits", "verify") or before_run:
            continue
        ran = e["type"] == "review_result" and e["data"].get("ran")
        lane = "review" if ran else e["actor"]
        word = SPAN_WORDS.get(e["type"], e["type"])
        start, end = rel(prev), rel(e["ts"])
        if spans and spans[-1]["lane"] == lane and spans[-1]["end"] == start:
            spans[-1]["end"] = end
            if word not in spans[-1]["label"].split(", "):
                spans[-1]["label"] += f", {word}"
        else:
            spans.append({"lane": lane, "start": start, "end": end, "label": word})
        if e["type"] == "plan":
            marks.append({"at": end, "label": "plan"})
        elif e["type"] == "checkpoint":
            marks.append({"at": end, "label": e["round"]})
        elif e["type"] == "pr":
            marks.append({"at": end, "label": "push" if e["data"].get("update") else "PR"})
        elif e["type"] == "intervention":
            marks.append({"at": end, "label": "lead"})
        prev = e["ts"]
    return spans, marks


def phase_bands(run: Run, rel) -> List[Dict[str, Any]]:
    events = run.events
    end = rel(events[-1]["ts"])
    first_build = next((e["seq"] for e in events if e["type"] in ("checkpoint", "pr")), None)
    plan_ts = [rel(e["ts"]) for e in events
               if e.get("round") == "plan" and (first_build is None or e["seq"] < first_build)]
    pr = next((e for e in events if e["type"] == "pr"), None)
    build_end = rel(pr["ts"]) if pr else end
    plan_end = min(max(plan_ts), build_end) if plan_ts else (0.0 if first_build is not None else end)
    bands = [{"label": "Plan", "start": 0.0, "end": plan_end}]
    if build_end > plan_end:
        bands.append({"label": "Build", "start": plan_end, "end": build_end})
    if pr and end > build_end:
        # After the pull request the lead either reviews it or re-checks what an
        # earlier review found.
        recheck = run.review_at("before_run") and not run.review_at("after_pr")
        bands.append({"label": "Re-check" if recheck else "Review", "start": build_end, "end": end})
    return bands


# ---------------------------------------------------------------------- main

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cct.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="create a run folder and record the brief")
    p.add_argument("run_dir")
    p.add_argument("--brief", required=True)
    p.add_argument("--at", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("post", help="record one turn, or a list of turns, from a JSON file")
    p.add_argument("run_dir")
    p.add_argument("--actor", required=True, choices=["coder", "critic", "lead"],
                   help="who wrote the turn; a worker's file may hold only that worker's turns")
    p.add_argument("--file", required=True, help="turn JSON file, or - for stdin")
    p.add_argument("--at", help="record a past time (UTC ISO 8601) when importing a turn")
    p.set_defaults(func=cmd_post)
    p = sub.add_parser("state", help="whose turn it is, open items and stall signals")
    p.add_argument("run_dir")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_state)
    p = sub.add_parser("turn", help="write the brief for a worker's next turn and print the handoff")
    p.add_argument("run_dir")
    p.add_argument("--for", dest="for_", required=True, choices=["coder", "critic"])
    p.add_argument("--full", action="store_true",
                   help="print the whole brief instead of writing it to the run folder, for a "
                        "worker that cannot read the run folder")
    p.set_defaults(func=cmd_turn)
    p = sub.add_parser("show", help="print an item, an event or the item list")
    p.add_argument("run_dir")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--item")
    g.add_argument("--event", type=int)
    g.add_argument("--items", action="store_true")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("verify", help="run the brief's check commands at the last checkpoint and "
                                      "record the results; exits 1 when one fails")
    p.add_argument("run_dir")
    p.add_argument("--only", nargs="+", metavar="ID", help="only these criteria")
    p.add_argument("--timeout", type=float, default=VERIFY_TIMEOUT,
                   help="seconds each command may run (default: %(default)s)")
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser("stats", help="compute report statistics from the ledger and git")
    p.add_argument("run_dir")
    p.add_argument("--out")
    p.set_defaults(func=cmd_stats)
    p = sub.add_parser("tidy", help="after the merge: remove the run's working files, keep the report")
    p.add_argument("run_dir")
    p.add_argument("--merged", action="store_true",
                   help="you confirmed that the run's pull request is merged; tidy refuses without it")
    p.add_argument("--worktree", action="store_true",
                   help="also remove the coder's clean linked worktree and its merged local branch")
    p.set_defaults(func=cmd_tidy)
    p = sub.add_parser("experiment", help="whether competing plans add signal, from the stats.json "
                                          "files below the given folders")
    p.add_argument("dirs", nargs="+", metavar="DIR")
    p.set_defaults(func=cmd_experiment)
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except CctError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
