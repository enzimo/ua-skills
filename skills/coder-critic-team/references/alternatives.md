# Competing Plans

A trial. `cct.py init` picks about 10% of the runs that open a new pull request
and refuses to start them until two plans were compared. Do this only when
`init` says the run was drawn, or when the person asks for competing plans.
Never start it on your own judgment: that would spoil the comparison. The draw
follows from the run folder's and the branch's names; do not change them to
avoid it or to get it.

It compares plans, not code. One coder still builds the change, and the critic
still reviews the full plan and every checkpoint.

1. **Set the criteria first.** Write three to six, in order of weight, from the
   brief: for example fits the existing design, failure handling, migration
   cost, size of the change. Do not change them after you read a plan.
2. **Get two plans.** Start two planners in parallel, on different models: the
   coder's and the critic's default model. When only one is available, run it
   twice. The **usual plan** is the one from the model that will run as the
   coder; with one model, name it before they start. Give both the same draft
   brief and the checkout to read, but not the criteria's weights, each other's
   work or your own preference. Each returns, in one page:
   - the design and the interfaces or schema it fixes;
   - how it handles failure and existing data or callers;
   - what it costs, what it rules out later, and its biggest risk;
   - the evidence in the code it relies on, with file and line.
3. **Judge them blind, and review the usual plan alone.** Start both at once:
   - *Judge:* label the plans A and B in random order, and remove model names
     and anything else that shows the author. Give both and the criteria to a
     fresh agent that wrote neither. It scores each criterion with a reason,
     checks the evidence in the code and both plans against the brief, and
     names the better plan.
   - *Reviewer:* give the usual plan alone to a fresh agent on the critic's
     model, with the brief, `references/critic.md` and
     `references/protocol.md`. Do not mention a second plan. This shows what an
     ordinary run would have caught anyway.
4. **List the gains.** When the scores are in, tell the judge which label is the
   usual plan, but not why. It lists each **gain**: what the other plan has that
   the usual one lacks. A gain is a `defect` only when the usual plan would
   break the brief or existing behavior, with the code or brief line that shows
   it. Everything else is an `improvement`. Only then give it the review and ask
   which gains the review also raised: that is `review_found`. Only a defect the
   review missed counts as signal.
5. **Decide.** You choose; the judge advises. When the choice changes the agreed
   outcome or needs the person's authority, explain both options with a
   recommendation and ask first. When both plans fail the brief, clarify the
   brief instead of merging them.
6. **Write it into the brief.** Put the chosen design, the gains taken over and
   any blocker the reviewer found that still applies in `context.notes`, with
   the reasons. Do not say there that two plans were compared: the workers
   should treat it like any other brief, and neither is bound to a detail the
   code proves wrong. Record the comparison in `competing_plans`, which
   `cct.py` does not show them, and run `init` again:

```json
"competing_plans": {
  "usual": "B", "chosen": "A",
  "models": {"A": "claude-opus-5-6", "B": "gemini-4-neon",
             "judge": "claude-opus-5-6", "reviewer": "claude-opus-5-6"},
  "minutes": 24,
  "gains": [{"kind": "defect", "review_found": false,
             "text": "Plan B loses the retry token on restart",
             "evidence": "src/relay/worker.py:88 keeps it in memory; criterion A2"}]
}
```

`minutes` runs from starting the planners to the decision. Use `"gains": []`
when the other plan added nothing; that is a result too. Add
`"requested": true` when the person asked for competing plans: such a run stays
out of the trial. At the end, `acceptance` needs `plan_gains`: whether each gain
held in the final code, with the evidence you checked.

Keep the plans, scores and review beside the run folder, not in it: `init` needs
an empty folder. Stop a planner after 20 minutes without progress. When only one
plan arrives, the change leaves nothing to design, or the run is in Universal
Agents (its five waits leave none for planners), use
`"competing_plans": {"skipped": "<why>"}`. The trial still counts the run as
drawn, so skip for these reasons only, not to save time.

## Does it add signal?

`cct.py experiment DIR [DIR ...]` reads every `stats.json` below the folders
that hold your runs. A drawn run adds signal when the other plan exposed a
defect in the usual plan, the review of the usual plan alone missed it, and the
better answer held in the final code. The rule was set before the first drawn
run; do not change it while the trial runs:

- fewer than 10 drawn runs with two plans: too early to say;
- 30% or more add signal: propose keeping it, or drawing more runs;
- 10% or fewer: propose removing it;
- in between: look again at 20, and propose removing it if still under 30%.

The command also compares drawn runs with the rest. Runs differ so much that
this table shows harm, such as longer runs, long before it could prove a gain.
The person decides what happens to the trial.
