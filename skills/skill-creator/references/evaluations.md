# Skill Evaluations

Use this reference to test whether a skill improves task outcomes compared with
no skill or an earlier version.

## Case File (`evals/cases.json`)

Store optional test cases at `<skill>/evals/cases.json`. Skills without it stay
valid, and another program's `evals/evals.json` is ignored. The file must be
strict UTF-8 JSON (no duplicate keys, `NaN`, or `Infinity`, max depth 64, and
no unknown fields):

```json
{
  "version": 1,
  "cases": [
    {
      "id": "case-slug",
      "prompt": "Task prompt given identically to both sides.",
      "files": ["evals/files/input.txt"],
      "checks": [
        {"type": "file_exists", "path": "output.json"},
        {"type": "json_values", "path": "output.json", "values": {"items.0.ok": true}}
      ]
    }
  ]
}
```

- `id`: unique string matching `^[a-z0-9][a-z0-9_-]{0,63}$`.
- `files` (optional): skill-relative paths copied to the top of each run folder
  under their own filename; duplicate filenames and `answer.md`/`meta.json` are
  refused.
- Check types (each allows only `type` plus its listed fields; `answer.md` and
  `meta.json` are reserved by the scorer and refused as top-level `path` on all
  file checks):
  - `file_exists`: `path` (also refused on input filenames).
  - `answer_contains`, `answer_not_contains`: `text` (exact substring on `answer.md`).
  - `file_contains`, `file_not_contains`: `path`, `text` (missing or unreadable file fails both).
  - `json_values`: `path`, optional `values` (default `{}` checks strict JSON;
    dot-separated object keys and ASCII non-negative list indexes up to 100,000;
    `true`/`false` differ from `1`/`0`).
  - `script`: `path` to an existing `.py` or executable file inside the skill (no `args`).
    Runs only with `--allow-scripts`, with `shell=False`, `cwd` set to the run folder,
    `-E -s` for `.py` scripts, a clean environment (removing `PYTHON*`, `LD_*`,
    `DYLD_*`, and relative `PATH` entries), a timeout (`--script-timeout`,
    default `10`s), and process-group cleanup on every exit. Exit `0` passes and `1`
    (or other non-zero) fails; `126`, `127`, or failure to start stops scoring with
    exit `2`. A crash inside a check script also exits `1` and counts as a failed run,
    so test each script by hand on one good and one bad folder before running a trial.
    Check scripts must not change files or follow untrusted symlinks; the scorer also
    rejects any run folder holding escaping, self-targeting, or looping symlinks
    before any check or script runs.
- All paths must be printable relative POSIX paths (<= 512 chars) contained
  inside `<skill>` (inputs, scripts) or the run folder (outputs), links included.

## Running Both Sides Cleanly

Write and freeze `evals/cases.json` before improving the skill or starting runs.
Write prompts as a person would really ask, without repeating the skill's rules
in the prompt or input files. Keep format-knowledge checks (rules or field names
only the skill knows) out of `cases.json` and report them separately.

1. Start a new, empty results folder outside the skill folder for every skill
   version or iteration (or use a new side name); never copy onto an existing run
   folder. In Universal Agents, installed skills are read-only, so edit and test
   against a draft copy in the task folder.
2. Give the `with-skill` (or `old`/`new`) side a copy of the skill **without
   `evals/`**. That side gets the skill in one of two ways—either install that
   stripped copy only for that side, or prepend this exact line to its prompt:
   `Before starting, read and follow the skill instructions at <skill-copy>/SKILL.md.`
   Give `without-skill` no skill path and confirm the skill is not installed or
   discoverable in its environment or folder.
3. Start each helper with its working folder set to its own empty, neutrally
   named folder outside every repository (a helper started in a repository may
   receive its `AGENTS.md` or `CLAUDE.md`), holding only that case's `files`.
   Pass only the prompt (plus the one skill line on the skill side) and input
   files—never `cases.json`, checks, expected answers, or the word "test". If
   your program's helpers cannot set a different working folder, launch a
   separate non-interactive session from the neutral folder or use the "ask the
   person" route; otherwise state in the report that isolation was not achieved.
4. Run at least 4 fresh attempts per case per side using fresh helpers/subagents
   or fresh conversations, alternating sides with balanced concurrency. Give each
   paired attempt the same run id on both sides (`run-1`, `run-2`, ...). Where
   neither helpers nor fresh chats exist, prepare the folders and prompts and ask
   the person to run each side in fresh chats and save the outputs.
5. After each run finishes, copy its folder to `<results>/<side>/<case-id>/<run-id>/`
   (leave out environments such as `.venv`, whose links leave the folder),
   save the reply in `answer.md`, and write `meta.json` yourself (never let the
   helper write it): `{"status": "ok"}`, plus optional measured `tokens`
   (non-negative int), `seconds` (non-negative finite number; never estimate),
   and `version` (non-empty string; if set, every run on a side must match).
6. Before scoring, inspect transcripts (or answers when transcripts are absent):
   confirm every `with-skill` (or `old`/`new`) run actually opened the intended
   `SKILL.md`, and check for reads of `evals/` or of the skill on `without-skill`
   (state when transcripts cannot be checked). Mark any skill-side run that never
   opened the skill, or any run that was contaminated, timed out, or errored,
   non-`"ok"` so it is scored as `missing`. Replace a run only for those four
   reasons on both sides alike: keep the replaced run's folder with its non-`"ok"`
   status, save the replacement next to it under a new run id, and list every
   replacement.

## Scoring, Verdicts, and Packaging

```bash
# Run from the skill-creator folder (in Universal Agents, prefix "${SKILLS_DIR}/skill-creator/"):
python3 scripts/quick_validate.py <skill-dir>
python3 scripts/score_evals.py <skill-dir> <results-dir> \
  [--baseline without-skill] [--candidate with-skill] [--allow-scripts]
```

- A run passes only when every check in its case passes. Missing `meta.json`,
  any status other than `"ok"`, missing/empty `answer.md`, an escaping symlink in
  the run folder, or a run absent on one side is reported as `missing` with its
  reason. Unequal missing or unfinished attempt counts print a warning even when
  run ids differ.
- **Verdict rule** (needs `>= 4` complete runs per side; fewer prints `not enough runs (needs 4 per side)`):
  - `passes`: two-sided Fisher exact test (`p <= 0.05`) -> `better`, `worse`, or
    `no difference shown` (at 4 runs per side only 4/4 vs 0/4 crosses `0.05`; at
    5 runs, 5/5 vs 1/5 suffices; each test still has up to a 5% error rate).
  - `tokens` and `seconds` (independent of passes, when saved): non-overlapping
    `min..max` ranges -> `cheaper`/`dearer`, `faster`/`slower`, or `no difference shown`.
  - Overall compares passes within eligible cases (`>= 4` complete runs on both
    sides) using an exact stratified Fisher test, prints `Passes by case`, notes
    on the overall `Passes` line itself when no single case reached `better` or
    `worse`, warns on uneven counts, single-case drivers, opposite-direction
    cases, or unknown case folders, summarizes `tokens` and `seconds` per case,
    and notes that repeated runs of one case are not independent evidence.
- **Packaging**: `package_skill.py` and `scripts/build_release.py` validate
  `evals/cases.json` first and exclude `evals/` from `.zip` files. In Universal
  Agents, before proposing a draft with `plan_team_skill_change`, copy the draft
  without `evals/` so test cases are not installed with the skill.

## Manual Trigger-Prompt Check

Trigger prompts are not stored in `evals/cases.json` or scored by
`score_evals.py`. To tune `description` (see "Description Optimization" in
`SKILL.md`), write prompts that should trigger the skill, prompts for similar
skills (distractors), and out-of-scope near-misses. Run each several times in
fresh contexts with the skill installed/listed but unnamed, record whether the
right skill opens, and tighten `description` from the misses.
