# Changelog

All notable changes to this project are documented in this file. This project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `coder-critic-team`: `cct.py verify` runs the brief's `check` commands at the
  last checkpoint, with a timeout, and records the results as criteria checks.
- `coder-critic-team`: a trial of two independent plans, judged blind before the
  run (`references/alternatives.md`). `cct.py init` draws 10% of the runs that
  open a new pull request; the person can also ask for it. One coder still
  builds the change and the critic reviews all of it. `cct.py experiment` says
  from the runs' `stats.json` files whether the second plan added anything a
  plan review would have missed.
- `skill-creator`: `quick_validate.py` enforces a `<!-- max-chars: N -->` line
  under a Markdown heading as the size limit of that section, or of the whole
  file under its top heading.
- `skill-creator`: optional per-skill evaluation cases (`evals/cases.json`),
  deterministic baseline-vs-candidate scoring (`scripts/score_evals.py`,
  stdlib-only for Python 3.11+ with two-sided Fisher exact pass verdicts
  stratified within cases overall, non-overlapping range verdicts for tokens and
  seconds, opt-in `--allow-scripts` check scripts with clean environment and
  process-group cleanup, and missing-run/asymmetry warnings), `quick_validate.py`
  validation of `evals/cases.json`, `evals/` exclusion from `package_skill.py`
  and `scripts/build_release.py` archives, concise workflow guidance in
  `SKILL.md`, and detailed format/isolation/trigger-check guidance in
  `references/evaluations.md`. `quick_validate.py` now refuses any skill in
  which a `.md` file is a symbolic link to a file outside the skill folder;
  copy the file into the skill instead.
- `single-page-site`: added `evals/cases.json` with three evaluation cases,
  input files, and read-only check scripts for trial runs.

### Changed

- `coder-critic-team`: a final or fix-round checkpoint and a `ready_to_merge`
  close are refused when a test fails that is not listed in `known_failures`,
  when no test passed, when a deterministic check failed, or when a criterion
  that passed before now fails. The lead can waive the test run, with a reason,
  for a change that has nothing to test. Runs already closed are unaffected; a
  run still open meets the new checks at its next turn.
- `coder-critic-team`: a blocking critique needs a location and evidence: a
  failing test or probe, a traced path, or the line of the brief or contract it
  breaks. Security, concurrency, data integrity and compatibility critiques may
  name the check that would settle them instead. The critic may run probes in a
  throwaway copy of the checkout.
- `coder-critic-team`: fine-tuning first asks whether code can enforce a fix,
  scores candidates blind, records how each score was obtained, and tries
  removing rules, judged on harm alone.
- `coder-critic-team`: the shared protocol has four Trigger checks (database
  lock order and snapshots, tests that prove a guard or wiring call, owner and
  credential fallbacks, interface focus and request races) that apply only when
  a change meets their trigger. The lead starts the brief's test commands once
  before `cct.py init`, and a review recorded in Critic Observer is linked by
  run ID.
- `crawl4ai`: instruct agents to treat empty or JavaScript-shell responses as
  failed reads, retry late-loading pages such as public X posts with
  `crawl4ai_crawl` and explicit `crawler_config` wait settings, and read
  offloaded JSON results directly via `inspect_tool_result_artifact`
  (`action="read_json"`, `json_path="results[0].markdown.raw_markdown"`, and
  `start_char` pagination).
- `coder-critic-team`: updated default model and fallback chains to use Claude
  Opus 5.6 (`claude-opus-5-6`) in place of Claude Fable 5.2 and Claude Opus 5.5
  (coder: Gemini 4 Neon -> Claude Opus 5.6 -> ask; critic and orchestrator:
  Claude Opus 5.6 -> Gemini 4 Neon -> ask).
- `coder-critic-team`: an acceptance criterion decided by measurements names
  the real measurement and its repeat runs. Cheap stand-ins such as prompt
  sizes only choose which variants to measure. The baseline is rerun first to
  see how much it varies, and the evidence notes where stand-ins and real
  results disagreed.
- `user-onboarding-guide`: resuming reads the saved progress fact with
  `memory(action="list")` or `read_memory_facts`, because the memory section in
  the prompt now shows one short line per fact without tags or metadata
  (Universal Agents pull request 255).
- `long-horizon-plan-execution`: a task waiting for an access decision or a
  tool setup now resumes on a fresh turn with a note stating the decision or
  per-tool setup result; a second `request_access` call submits a new request
  instead of returning the saved decision (Universal Agents pull request 252).
- `gog`: documented the broker's folder-access check before staging input files
  or writing output files (Universal Agents pull request 234).
- `user-onboarding-guide`: updated the administrator steps to mention
  **Settings → Team → File Retention** (file/database retention periods and
  per-person/team storage warning steps) and Status page storage growth,
  overdue-retention, and high-revision knowledge page items (Universal Agents
  pull requests 249 and 250).
- `coder-critic-team`: pull request descriptions stay short. They say what
  the pull request does (the problem, the behavior, breaking changes and
  operator steps, how it was tested) and leave the run's critiques, rulings,
  review findings and follow-ups to the run report and design documents. A
  fix round rewrites the description instead of adding a section.
- `long-horizon-plan-execution`: the Universal Agents runtime mapping lists
  `wait` / `long_wait` for a bounded pause inside the current task, next to
  schedules and heartbeat items for work that continues in a later session, and
  says a short `wait` for an outside process inside a work session is fine when
  it ends well before the checkpoint reserve. The mapping says the wait budget
  is per task (a delegated subtask has its own), that a paused wait survives a
  restart and that a wait outlasting its worker's shutdown fails the task
  (Universal Agents pull requests 198 and 207).
- `long-horizon-plan-execution`: the Universal Agents runtime mapping says a
  work-session step that pauses for a person's decision at its boundary keeps
  its pause and ends the session with the runtime's degraded checkpoint
  (Universal Agents pull request 158).

### Added

- `headless` sets up, hardens, verifies, and updates headless macOS (Apple
  silicon), Linux (NixOS, Debian, Ubuntu, Fedora), and Windows (11 or Server
  2025) machines over SSH, adapted from the MIT-licensed `kunchenguid/headless`
  baseline. Every credential (admin passwords, SSH private keys, passphrases,
  Tailscale auth keys, and CLI tokens) stays in a credential store, Tailscale
  is strongly recommended and enabled by default (`--no-tailscale` to opt out),
  and config files use UA-safe `headless.conf` naming. Includes dedicated
  workflows for Universal Agents (UA credential store and verified broker/SSH
  boundaries) and T3 Code (full T3 fleet integration with `t3`, `claude`,
  `codex`, `agy`, background service, Tailscale Serve / T3 Connect, and
  bidirectional environment linking).

- `coder-critic-team` runs a code change with a lead, a coder and a critic. The
  coder plans first and the critic reviews the plan across nine lenses; the
  coder answers each critique, the critic gets one last word, and a maintained
  blocking critique goes to the lead. The coder then builds in committed
  checkpoints that the critic reviews, opens the pull request, and the lead
  runs `project-review-process`, sends blocking findings, and any other open
  finding worth fixing now, back for one fix round with the lead's note in both
  workers' briefs, and files the rest as issues. `scripts/cct.py` keeps the run ledger,
  says whose turn it is, writes each worker's turn brief and computes the
  statistics; `scripts/render_report.py` validates those statistics and renders
  a script-free report with its own design (`references/report-design.md`),
  inline in T3 Code or as a standalone light and dark page. The skill maps the protocol to T3 Code,
  Claude Code, Codex and Universal Agents.
  A run can also continue an existing pull request (`pull_request` in the
  brief) and fix the findings of a review that ran before it: the lead records
  that review first, each checkpoint names the findings it fixes, and the lead
  re-checks every finding after the push. The lead hands each worker a
  two-line handoff naming the brief file instead of pasting the brief. The
  in-thread report is a compact form of the whole report, shown from its file.
  In Universal Agents the lead publishes the report as a hosted page from the
  run's `stats.json` (`publish_single_page_site` with `site_kind="report"` and
  `site_spec_path`) and attaches it as a file only when the team's Universal
  Agents cannot; the turn mapping keeps every task within the runtime's limit
  of five waits, with numbered coder escalations and a planned budget for the
  lead's request. `cct.py init` records where the work branch leaves the
  newer of the base and its remote-tracking branch as the commit the run
  starts from (an existing pull request's head for one), so a stale local
  base branch no longer adds other commits to the diffs and totals. Once the pull request is merged,
  `cct.py tidy` removes the run's working files and keeps the report; with
  `--worktree` it also removes the coder's clean worktree and merged local
  branch, never by force.

### Changed

- `gog` and `user-onboarding-guide` say that Web Chat now shows the secure
  broker's pages inside the chat (with **Open in its own tab** and **Decline**),
  while other chats still get a link; Google's own sign-in still opens in a new
  tab.

- `user-onboarding-guide` describes Web Chat's thread list as Universal Agents
  0.10 shows it: sections (Needs you, Pinned, Recent, Snoozed, Dismissed), a
  menu on right-click or press and hold to pin, snooze, dismiss, rename or
  delete a thread, and a hover preview of its last messages. It keeps the
  pencil and archive buttons for instances before 0.10.

- `user-onboarding-guide`'s files step says that files stay usable later in
  the same chat while the team still stores them (**Settings → Team → File
  Retention** sets the days), including files sent while a request runs and
  with an answer to the assistant's question. Files from another chat, from
  before the update that keeps files with a chat, or no longer stored are sent
  again.

- `user-onboarding-guide` handles the refusals Universal Agents 0.10 gives a
  request whose memory fact someone else changed while it ran: after
  `change_conflict` or `needs_person_decision` it does not save the tour
  progress over the other change and tells the user where the tour stopped.
  The repository's agent instructions describe both refusals.

- `user-onboarding-guide` explains **Run concurrently**, the Web Chat switch
  that replaced **Launch parallel thread**: a saved setting of each chat that
  keeps its conversation and history, is locked while the chat works on a
  request, and lets the team lead work on the chat's requests, and on the runs
  of schedules and Objective work set up there while it is on, at the same time
  as its other work. It suggests the switch for work that does not change the
  same things as the person's other running requests.

- `long-horizon-plan-execution` no longer tells the agent to stop duplicate
  tasks with `control_task_queue`. That tool now pauses, resumes or stops only
  tasks of the request the agent is working on; for a duplicate or any other
  request, the agent reports the task ID and tells the person to ask in that
  request's own thread or to stop it with `/stop task <task_id>`.
- `user-onboarding-guide` saves tour progress with the `record_digest` of the
  listed progress fact. Universal Agents refuses an agent's memory replace or
  delete without the version of the fact it read, so a delayed change cannot
  overwrite a newer one or reach a different fact that took over its number.
  If the replace is refused with `changed_since_read`, the guide lists again.
- Personal-details checks now come from the shared project template:
  `scripts/check_personal_details.py` also checks commit identities, commit
  messages and every line in history; Git hooks in `.githooks/` run it before
  commits and pushes; the **Personal details** workflow runs it in CI. The rules
  moved from `README.md` to `CONTRIBUTING.md`, and
  `docs/personal-details-cleanup.md` covers what to do when a detail was already
  pushed. The allowlist includes the reviewed GitHub web-merge author identity.
- `long-horizon-plan-execution` no longer tells the team lead to use research
  runs, a plan tree, a work ledger or a limit on parallel Objective work. Those
  tools never shipped in Universal Agents, so the instructions named tools the
  team lead does not have. The skill now matches the copy Universal Agents
  ships, and its runtime mapping was checked against current code:
  `authorize_scheduled_job_access` gives access to the schedule itself; during
  a scheduled job's run a person decides each access request; `request_access`
  takes a tool and a level but no operation; workflow steps are reported with
  `update_access_workflow`; and the team lead reaches the team's Objectives and
  those of the person it works for.
- `xurl` tells the agent to call `request_access` with the `tool_id` (normally
  `cli:x`) and `level` a refusal names, without an operation: access is to a
  whole tool at a level.
- `long-horizon-plan-execution` describes how Objective status changes now
  behave in Universal Agents: `objectives(action="update_status")` applies the
  same change as the person's Runtime Controls, so pausing or closing an
  Objective also pauses its bounded work sessions and resuming turns back on
  only what a control paused, while system-managed schedules stay as they are
  and are named in `lifecycle_warnings`; the tool refuses `deleting` and
  `deleted`, which come only from the person's own deletion; each status offers
  only some Runtime Controls, and repeating the control that set the current
  status retries what did not finish; and a task that ends while its Objective
  is paused or being deleted leaves it that way.
- `long-horizon-plan-execution` tells the team lead to change an Objective from
  what it last read: `objectives(action="get")`, `list` and `create_objective`
  return the Objective's `version`, and `update_progress` and `update_status`
  need it as `expected_version`. A `changed_since_read` refusal means another
  request changed its definition or success criteria, so the team lead reads
  it again and decides on what it says now. Status, progress and runtime links
  do not change the version. This needs a Universal Agents
  release where the Objective tools take a version.

## [0.2.0] - 2026-10-15

The repository was recreated without its earlier history. The `0.1.0` tag and
its release archives are retired; this is the first release of the new
repository.

### Changed

- `user-onboarding-guide` greets with made-up names in its example first
  greeting, and `gog` uses `you@example.com` as its sample account. A new test
  fails when a tracked file contains a real-looking email address, phone number
  or personal home folder path; `README.md` ("Personal Details") lists what stays
  out of the repository and which placeholders to use.

- `gog` explains paging: gog returns one page of results, and when the JSON
  includes `nextPageToken` the agent repeats the command with
  `--page <nextPageToken>` until no token comes back. A check that must see
  every match is complete only after the last page. This needs a Universal
  Agents release where the broker no longer hides paging bookmarks.

- The long-horizon runtime mapping names Universal Agents' Objective action tools,
  `objective_work_sessions` and `objective_work_profiles`, which replaced the nine
  work-session and profile functions (`suggest_objective_work_session` and the rest).
  `propose_objective_work_profile` keeps its name.

- `crawl4ai` and the repository notes name Universal Agents' `mcp_connections`
  tool (`mcp_connections(action="list"|"propose")`), which replaced
  `list_mcp_connections` and `propose_mcp_connection`.

- `user-onboarding-guide` saves its progress with Universal Agents' `memory`
  tool (`memory(action="list"|"replace"|"create", bank="usermem")`), which
  replaced `list_usermem`, `replace_usermem` and `create_usermem`.

- `xurl`, `crawl4ai`, `skill-creator` and the long-horizon runtime mapping say
  which of TeamLead's tool groups load on request in Universal Agents
  (objectives, solution variations, access workflows and proposals, MCP and
  specialists, team skills) and that it loads them
  with `use_tools(tool_ids=[...])` before calling their functions. Plan
  execution and recovery stay in its tool list, and objective work sessions
  already have the objectives tools.

- `xurl`, `hf-cli`, `gog`, `crawl4ai`, `brave-search` and
  `user-onboarding-guide` follow Universal Agents' per-team sharing choice for
  each service that takes both a person's own and the team's account. Shared:
  the team's account serves anyone who has not linked their own. Private: the
  team's account is never used, not even for work that serves no person, and
  `/link <tool> team` is refused. `/accounts` shows the choices, and owners and
  administrators change them with `/accounts share <tool>` and
  `/accounts private <tool>`. `xurl` says that X starts private, so the team's
  X account is the fallback only after `/accounts share cli:x`, and tells agents
  never to request the team's X account while X is private. `hf-cli`,
  `brave-search` and the Crawl4AI MCP connection (`crawl4ai`) say that the
  team's account is used only while shared (the default); `crawl4ai` also says
  that the Crawl4AI web tool (`http:crawl4ai`) takes only the team's token and
  is always shared. `gog` says that Google Workspace is always private.
  `user-onboarding-guide` explains `/accounts` to administrators and that people
  added from now on may use the team's model keys unless an administrator sends
  `/accounts private model` (`--own-keys` and `/user team-keys` still decide
  per person). It also tells administrators that a new person sees their
  first-time setup (their own model when needed, their own account for each
  private service someone in the team already uses) on their first message,
  and that `/setup` repeats it.

- The long-horizon runtime mapping and the repository guidance follow
  Universal Agents' "access follows the work": workers keep no access of their
  own, each task gets what TeamLead may hand on, TeamLead asks with
  `request_access` and `hand_on=true`, and scheduled jobs a worker runs hold
  their own access. TeamLead keeps its access in its scheduled runs, and
  workers in TeamLead's schedules and the runtime's timers get what it hands
  on. `give_access` is gone, and `request_access` takes no `operation`.

- `gh`, `gog`, `xurl` and the long-horizon runtime mapping use `/link <tool id>`,
  the one command people now use for every tool's account: `/link cli:github`
  (`web`, `web-all`), `/link cli:google` (`json_token`) and `/link cli:x`.
  `/auth github ...` and `/auth google [web|json_token|credentials]` are gone;
  a person's own Google sign-in app is pasted on the `/link cli:google` page,
  and `/auth google team_client` stays for administrators. `xurl` says that X
  uses the person's own X browser sign-in first, then the team's linked X
  account (`/link cli:x team`, administrators only); people no longer link a
  personal X account, and a call with neither fails with `x_account_missing`.
  Its command reference explains the team's X app (`/auth x team_client`).

- `brave-search` and `crawl4ai` say that the Brave Search and Crawl4AI keys
  are linked accounts in the credential store (`http:brave-search`,
  `http:crawl4ai`, `mcp:crawl4ai`), which the broker adds to each request,
  never environment variables; a missing key is fixed with `/link <tool> team`.
  The shipped Crawl4AI connection uses a credential slot, and the shell `curl`
  examples are only for use outside Universal Agents.

- `gog`, `gh`, `hf-cli` and `xurl` say that each person's own sign-in or
  account link is used only for that person's work and that no tool token comes
  from environment variables. `gog` explains the team's Google sign-in app
  (`/auth google team_client`, administrators only), a person's own app, and the
  new `google_oauth_client_missing`, `google_keyring_password_missing` and
  `person_required` results; `hf-cli` adds the `model.info` broker action.

- `crawl4ai` follows the Universal Agents MCP grants model: the server is the
  tool `mcp:crawl4ai`, installed on one Inbox card (an access proposal) and
  used while the agent holds access for the person it works for; full access
  covers every Crawl4AI tool. `plan_mcp_connection_activation`,
  `load_mcp_connection_tools` and per-agent-type attachment are gone.

- `crawl4ai` tells agents to read `load_status` from `find_tools` and
  `list_mcp_connections` when its tools are missing: the server is not
  answering (retried for a limited time, then administrators are told) or the
  broker refused.

- `single-page-site` says that a published page is written into `sites/` of
  the person's folder and served only while it matches what the tool wrote, so
  agents change a page by publishing again with `update_site_id`, not by
  editing the file. Anyone with a page link can open it; its chat works only
  for the person it was made for, signed in to Web Chat.

- `markitdown` says that the Universal Agents code sandbox keeps commands off
  the network unless the agent holds full access to shell commands, so the
  first `uvx` download of MarkItDown may need `request_access` with
  `tool_id='code:shell'` and `level='full'`. Inputs and outputs may also be in
  a folder the agent was given, such as a registered data folder.

- `xurl`, `hf-cli`, `crawl4ai`, `brave-search`, and the long-horizon runtime
  mapping use Universal Agents account links instead of credential bindings:
  broker requests carry no credential key or binding id, and a missing account
  is fixed by linking a stored credential to the tool (`cli:x`,
  `cli:huggingface`, `mcp:<connection>`, or an operator-defined `http:*` web
  API tool).
- `xurl`, `crawl4ai`, and the long-horizon runtime mapping describe only the
  current Universal Agents access model: a refused call names the tool and
  level to ask for with `request_access`, TeamLead hands access on with
  `give_access`, and a person decides the rest in the Inbox. Mentions of
  delegation envelopes, routine delegation recommendations, Cedar resources,
  and human interaction records are removed.

## [0.1.0] - 2026-08-13

### Added

- Initial curated collection of Universal Agents skills.
- Deterministic per-skill release archives and SHA-256 checksums.
- Automated validation and GitHub release publishing for version tags.

[Unreleased]: https://github.com/enzimo/ua-skills/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/enzimo/ua-skills/releases/tag/v0.2.0
