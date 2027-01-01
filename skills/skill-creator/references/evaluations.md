# Skill Evaluations

Use this reference to test whether a skill improves task outcomes compared with
no skill or an earlier version.

## Case File (`evals/cases.json`)

Store optional test cases at `<skill>/evals/cases.json`. Skills without it stay
valid, and another program's `evals/evals.json` is ignored. The file must be
strict UTF-8 JSON (no duplicate keys, `NaN`, or `Infinity`, and no unknown
fields):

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
- Check types (each allows only `type` plus its listed fields):
  - `file_exists`: `path` (cannot be `answer.md`, `meta.json`, or an input name).
  - `answer_contains`, `answer_not_contains`: `text` (exact substring on `answer.md`).
  - `file_contains`, `file_not_contains`: `path`, `text` (missing or unreadable file fails both).
  - `json_values`: `path`, optional `values` (default `{}` checks strict JSON;
    dot-separated object keys and ASCII non-negative list indexes; `true`/`false` differ from `1`/`0`).
  - `script`: `path` to an existing `.py` or executable file inside the skill (no `args`).
    Runs only with `--allow-scripts`, with `shell=False`, `cwd` set to the run folder, a
    timeout (`--script-timeout`, default `10`s), and process-group cleanup on every exit.
    Exit `0` passes and `1` (or other non-zero) fails; `126`, `127`, or failure to start
    stops scoring with exit `2`. A crash inside a check script also exits `1` and counts as
    a failed run, so test each script by hand on one good and one bad folder before running
    a trial. Check scripts work in the run folder itself and must not change files there.
- All paths must be relative POSIX paths contained inside `<skill>` (inputs,
  scripts) or the run folder (checked outputs), symlinks included.

## Running Both Sides Cleanly

Write and freeze `evals/cases.json` before improving the skill or starting runs.
Write prompts as a person would really ask, without repeating the skill's rules
in the prompt or input files. Keep format-knowledge checks (rules or field names
only the skill knows) out of `cases.json` and report them separately.

1. Keep results outside the skill folder. In Universal Agents, installed skills
   are read-only, so edit and test against a draft copy in the task folder.
2. Give the `with-skill` (or `old`/`new`) side a copy of the skill **without
   `evals/`**. Give `without-skill` no skill path and confirm the skill is not
   installed or discoverable in its environment or folder.
3. Start each helper with its working folder set to its own empty, neutrally
   named folder outside every repository (a helper started in the repository may
   receive its `AGENTS.md` or `CLAUDE.md`), holding only that case's `files`.
   Pass only the prompt and input files—never `cases.json`, checks, expected
   answers, or the word "test".
4. Run at least 4 fresh attempts per case per side using fresh helpers/subagents
   or fresh conversations, alternating sides with balanced concurrency. Where
   neither exists, prepare the neutral folders and prompts and ask the person to
   run each side in fresh chats and save the outputs.
5. After each run finishes, copy its folder to `<results>/<side>/<case-id>/<run-id>/`,
   save the reply in `answer.md`, and write `meta.json` yourself (never let the
   helper write it): `{"status": "ok"}`, plus optional measured `tokens`
   (non-negative int) and `seconds` (non-negative finite number; never estimate).
6. Inspect transcripts before scoring for reads of `evals/` or of the skill on
   `without-skill`, and state when transcripts cannot be checked. Mark bad runs
   non-`"ok"`; replace a run only for contamination, timeout, or runtime error,
   on both sides alike, and list every replacement in the report.

## Scoring, Verdicts, and Packaging

```bash
python skills/skill-creator/scripts/quick_validate.py <skill-dir>
python skills/skill-creator/scripts/score_evals.py <skill-dir> <results-dir> \
  [--baseline without-skill] [--candidate with-skill] [--allow-scripts]
```

- A run passes only when every check in its case passes. Missing `meta.json`,
  any status other than `"ok"`, missing/empty `answer.md`, or a run absent on
  one side is reported as `missing` with its reason (never pass or fail).
  Unequal missing counts print a warning.
- **Verdict rule** (needs `>= 4` complete runs per side; fewer prints `not enough runs (needs 4 per side)`):
  - `passes`: two-sided Fisher exact test (`p <= 0.05`) -> `better`, `worse`, or
    `no difference shown`. At 4 runs per side only 4/4 vs 0/4 crosses `0.05` (at
    5 runs, 5/5 vs 1/5 suffices); each test still has up to a 5% error rate.
  - `tokens` and `seconds` (independent of passes, when saved): non-overlapping
    `min..max` ranges -> `cheaper`/`dearer`, `faster`/`slower`, or `no difference shown`.
  - Overall pools `passes` only over eligible cases (`>= 4` complete runs on both
    sides), prints `Passes by case`, refuses pooled `better`/`worse` when no
    eligible case moved that way, warns on uneven counts, single-case drivers,
    opposite-direction cases, or unknown case folders, summarizes `tokens` and
    `seconds` per case, and notes that repeated runs of one case are not
    independent evidence about other tasks.
- **Packaging**: `package_skill.py` and `scripts/build_release.py` validate
  `evals/cases.json` first and exclude `evals/` from distributable `.zip` files.

## Manual Trigger-Prompt Check

Trigger prompts are not stored in `evals/cases.json` or scored by
`score_evals.py`. To tune `description` (see "Description Optimization" in
`SKILL.md`), write a few prompts that should trigger the skill, prompts for
similar skills (distractors), and out-of-scope near-misses. Run each several
times in fresh contexts with the skill installed/listed but unnamed, record
whether the right skill opens, and tighten `description` from the misses.
