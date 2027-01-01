# Agent Instructions (`AGENTS.md`)

Keep memory and Objective edits tied to the versions returned by their list or
detail tools. After `changed_since_read`, read the record again before deciding
what to change. After `change_conflict` (someone else changed the record while
the request ran), read its `brief` and change only fields the other writer did
not set; after `needs_person_decision`, leave the record and tell the person. Keep task controls within the agent's current request; direct
people to their own task controls for other requests.

This file guides AI agents when operating within the `ua-skills` repository.

Keep Crawl4AI setup aligned with the Universal Agents MCP model: an installed
server is the tool `mcp:crawl4ai`, and agents see its tools while they hold
access to it for the person they work for. A pending server is installed on
one Inbox card (`propose_access_change` with `mcp_servers`, or
`mcp_connections(action="propose")` for a new one) or by an administrator in the MCP
controls; full access to `mcp:crawl4ai` covers every Crawl4AI tool. A
connection whose operator configuration declares credential slots uses the
stored token linked to `mcp:crawl4ai` (the person's own link first, then the
team's while the team shares it). Never treat an OpenShell lease as MCP authority or copy a token into
configuration. Keep the `crawl4ai` skill aligned with Crawl4AI 0.9.x: treating
empty, near-empty, or JavaScript-shell HTTP 200 `crawl4ai_md` responses as
failed reads, falling back on late-loading JS-rendered SPAs (such as public
`x.com` posts) to `crawl4ai_crawl` with explicit `crawler_config` wait settings
(`css:` `wait_for`, `delay_before_return_html`, and optional `css_selector`), and
reading offloaded JSON results directly via
`inspect_tool_result_artifact(action="read_json", json_path=...)` and
`start_char` pagination.

## Intent is king
- Make sure you execute to intent rather than to your written plan. If you find during implementation of the plan that it is drifting from the intent, stop and adjust your approach. Executing to intent is **paramount**. We must make sure to verify that the intent is clear and whenever there are deviations in code or plan, to communicate with the user to clarify intent and to change the plan + code to execute to intent.

## Repository Purpose

This repository stores and manages Universal Agents (UA) Agent Skills under the `skills/` directory.

## Available Skills

The canonical list of available skills is maintained in `README.md` under "Available Skills". Update that table when adding, removing, or renaming skills under `skills/`.
The catalog includes `user-onboarding-guide` for Universal Agents first-run opt-in capability tours:
a core tour, then a menu of deeper topics, fitted to the chat app (the `Channel:` line) and to whether
the person is an administrator (the runtime's `Person you work for:` line). Keep the Web Chat labels and
the commands in its `references/` aligned with the Universal Agents Web Chat and `/help`, and show
administrator topics only to administrators.
Keep the screen tour aligned with the **Run concurrently** switch, a saved
setting of each chat that keeps its conversation and history and is locked
while the chat works on a request, and with **Retry**, which keeps the original
request, files and chat.
Keep the Knowledge tour aligned with editable **Home** articles and the
paginated **All pages** directory. Keep **All pages → Archived pages → Restore** current.
Describe archive proposals as preserving the current page's text and details,
with no **Edit, then publish** action.
Keep the files step aligned with how Universal Agents keeps uploads with a
chat: usable later in that chat only, while the team still stores them,
including files sent while a request runs and with an answer to the
assistant's question; files from before the update, or no longer stored, are
sent again. Retention days are the usual limit, not a promise that a file is
still stored. Never suggest reaching files sent in another chat.
The catalog includes `single-page-site` for generated articles, comparisons,
procedural how-tos, and browser-local interactive apps. Keep it aligned with
how Universal Agents serves pages: from `sites/` of the person's folder, only
while they match what the tool published, with the page chat limited to the
person the page was made for.
The catalog includes `long-horizon-plan-execution` for self-sustaining execution,
domain-procedure governance, independent Objective/Plan/Task lifecycles,
evolving completion criteria, actionable-frontier planning, level-specific
progress definitions, objective health, and adaptive recovery. Keep its
normative requirements synchronized with
`../ua-architecture/docs/SOP-OODA-Loop.md`; allow skill-only operational
refinements only when they preserve that SOP's meaning.
Keep it identical to the copy Universal Agents ships in
`custom_agents/skill_templates/long-horizon-plan-execution`, and name only
tools, commands and records that exist in current Universal Agents code.
Keep material replanning under the designated Plan owner, higher-order agent,
or human rather than allowing Task-local optimization to redefine the parent
outcome.
Keep its runtime mapping aligned with Universal Agents Objective work sessions,
including explicit acceptance, per-session activation, built-in and private
profile selection, exact custom-profile proposal acceptance, safe-boundary
yield, OODA checkpoint persistence, and closure of each session's Task without
keeping it waiting for the next timer tick. Before telling the owner to approve
something in the Inbox, confirm that a real access request or staged change is
waiting there.
Keep completion-failure recovery explicit: preserve checkpoints, verify the saved
Objective policy/schedule link and resume a blocked Objective after repair.
Keep selective solution variation bounded and discretionary. Treat candidate
evaluations and selections as advisory records rather than workspace isolation,
effect authority, integration, or final verification.
Keep durable-lesson guidance aligned with knowledge search, pages and notes.
Preserve review of team contributions made for a person.
The catalog includes `coder-critic-team` for supervised coder-and-critic
implementation. Keep important discoveries visible to the user as they arise,
with evidence, impact, choices and a recommendation where applicable. Require
the user's decision before dependent work exceeds the authorized brief;
preserve routine technical decisions within it. Pair agreement and a final
report do not replace timely communication. Keep its protocol, `scripts/cct.py`
validation and the role files consistent: the coder decides every critique except a blocking one the
critic maintains, which the lead rules on; the lead is the only ledger writer
and hands each worker the brief file `cct.py` wrote, by its path and
unchanged. Keep the two ways a run meets a review working: a review of the
new pull request, and a review from before the run whose findings the run
fixes on an existing pull request and the lead re-checks. A fix round may
take any open review finding, and its `note` reaches both workers' briefs.
Keep every report
number computed by `cct.py stats`, the report script-free, and
`references/report-design.md`, `assets/report.css` and
`scripts/render_report.py` in step. Keep the in-thread report the whole report
in compact form, shown from its file, and keep `render_report.py` reading
statistics of schema 1 and 2. Keep its Universal
Agents mapping limited to the existing `delegate_task` and
`needs_specialist_support` escalation, per-agent-type model settings,
`secure_cli` GitHub actions, the hosted report page published from the run's
`stats.json` with `publish_single_page_site(site_kind="report",
site_spec_path=...)`, with the `notify_user` attachment of `report.html` as
the fallback, and the limit of five waits per task, which the coder's
numbered escalations and the lead's planned request budget keep. Keep
`cct.py init` recording as the run's start where the work branch leaves the
newer of the base and its remote-tracking branch, or an existing pull
request's head on the remote. Keep `cct.py tidy` for runs whose pull request is merged: it removes
only the files the ledger names and keeps the report, and with `--worktree`
only a clean linked worktree and a branch git deletes without force. Keep its
model fallbacks (coder: Gemini 4 Neon `high` -> Claude Opus 5.6 `high` -> ask;
critic: Claude Opus 5.6 `high` -> Gemini 4 Neon `high` -> ask; orchestrator:
Claude Opus 5.6 `high` -> Gemini 4 Neon `high` -> ask), 20-minute
stuck-thread monitoring and relaunch guidance, Turn-0 Layer-1/Layer-2 criteria
paired-regret tracking (`criteria_checks`, `criteria_regressed`,
`layer1_failed`), and GUARD interactive 10-run fine-tuning guidance
(`references/evolution.md`) consistent across `SKILL.md`,
`references/runtimes.md`, `references/lead-turns.md`, `references/protocol.md`,
and `scripts/cct.py`.
Keep `cct.py` refusing work that only claims to be ready: a blocking critique
without a location or evidence, and a final or fix-round checkpoint or a
`ready_to_merge` close with new test failures, no passing test (unless the lead
waived it), a failing deterministic check or a regressed criterion. Only
`cct.py verify` writes a verify turn. Keep one coder and one critic per run; two
builds of the same change or two critics per checkpoint are not used. Two
independent plans before `init` (`references/alternatives.md`) are a trial:
`cct.py init` draws 10% of the runs that open a new pull request, and otherwise
only the person's request starts them. Keep the draw repeatable, the share and
the decision rule fixed while the trial runs, and the script and that file in
step. Keep
the `<!-- max-chars: N -->` limits in its role files and Trigger checks, which
`quick_validate.py` enforces.
The catalog's `markitdown` skill complements the Universal Agents bundled local
AnyDoc skill by owning broader formats, URLs, plugins, and OCR-related
workflows; do not blur that converter boundary with a silent fallback.
The catalog's `headless` skill adapts the MIT-licensed `kunchenguid/headless`
baseline for headless Mac, Linux, and Windows setup: keep every credential
(admin passwords, SSH private keys, passphrases, Tailscale auth keys, and CLI
tokens) in a credential store, keep Tailscale strongly recommended and on by
default (`--no-tailscale` to opt out), keep config filenames UA-safe
(`headless.conf` rather than `headless.env` so `sensitive_paths.py` does not
reject them), align Universal Agents guidance with the UA credential store and
real broker/SSH boundaries (`execution_control.ssh`, `cli:<name>` installed CLIs
with 120s timeout, or guided handoff), and align T3 Code guidance with full T3
fleet integration (`t3`, `claude`, `codex`, `agy`, background service, Tailscale
Serve / T3 Connect, and bidirectional environment linking without printing
pairing codes).

Keep skill security checks in Universal Agents' built-in reviewed installation
workflow, documented by `runtime-operations-workflows`, rather than a parallel
catalog installer. Preserve the required SkillSpector baseline, optional
task-model assessment, content-bound approval and broker-owned model keys.
Keep local-only evaluation available without model configuration; never
downgrade a selected model's failed assessment to a passing static-only plan.

## Core Rules for Agents

1. **Systematic Debugging:**
   - Refer to Systematic Debugging whenever diagnosing or fixing issues.
   - Do not attempt a fix without finding the root cause first.
   - Always write reproducing test cases.

2. **Documentation Sync Rule:**
   - Always read `README.md`, `CLAUDE.md`, and `AGENTS.md` at the beginning of the task.
   - Always update `README.md`, `CLAUDE.md`, and `AGENTS.md` before concluding any changes to the project.

3. **Writing Skills:**
   - Use `skills/skill-creator` to scope skills with concrete examples, bootstrap their files, validate and package them, and iterate from observed results.
   - Author skills as procedural anchors for capable agents. Define applicability, completion evidence, ordered decisions, checkpoints, failure recovery, and invalidating assumptions where they stabilize execution.
   - Keep names and descriptions concise and discriminating. Test materially revised skills with similar distractors and out-of-scope near-misses when routing quality matters.
   - Create `scripts/`, `references/`, and `assets/` only for a concrete execution role. Request resource directories explicitly from the initializer and load references only when the active procedure needs them.
   - Treat `quick_validate.py` as a structural gate, not proof of behavioral quality. Compare observable outcomes for substantial revisions and preserve success or failure labels when learning from trajectories.
   - Keep `skill-creator`'s evaluation tooling (`evals/cases.json` schema, `scripts/score_evals.py`, `scripts/quick_validate.py`, `references/evaluations.md`, and `evals/` exclusion in `package_skill.py` and `scripts/build_release.py`) synchronized and stdlib-only for Python 3.11+. `skills/single-page-site/evals/cases.json` provides a reference evaluation suite.
   - Skill instructions must be written in the **imperative/infinitive form**.
   - Frontmatter name must be `hyphen-case`, and description must be in third-person without `<` or `>` characters.
   - For skills that use credentials, instruct agents to check hydrated CLI/runtime auth, environment variables, secret-file mounts, or credential stores before requesting new credentials. Never instruct agents to request secrets in chat; direct users to the runtime credential collection form when new credentials are required.
   - Keep `skills/gog/SKILL.md` aligned with installed `gog` command help, the broker's canonical auth methods, Google's External Testing 7-day refresh-token rule, and the `secure_cli` provider/action/params request format, especially Gmail search/send params, `gog.exec` argv nesting, decoded-body behavior, and attachment-download behavior.
     Preserve the distinction between a renamed account's provider-reported email
     and a different account selected at consent; neither permits bypassing the
     account check.
   - For skills that run commands in Universal Agents, route shared process behavior through the runtime `shell-execution-workflows` skill. Keep domain skills focused on their own command flags and policy caveats; do not duplicate or contradict the shared RTK, timeout, working-directory, result, or broker-boundary contract.
   - For user-facing authorization updates, name the concrete server, tool,
     agent, credential, or action. On denial or failure, state what did not
     happen, why, and the next useful step. Keep attach, invoke, grant, lease,
     consumed, and revoke in technical details.

4. **Personal Details:**
   - Never put personal details in tracked files or commit metadata: no real names, handles, assistant names, emails, chat or account IDs, domains, machine or runner names, host paths, instance IDs, or copied chats, emails and logs. Use the placeholders and rules in `CONTRIBUTING.md` ("Personal details"), and summarize real incidents instead of copying them. Before the first commit in a clone or worktree, run `git config core.hooksPath .githooks` and check that `git config user.email` is a GitHub noreply address; run `python3 scripts/check_personal_details.py` before every push. If a personal detail was already pushed, stop and tell the user and follow `docs/personal-details-cleanup.md` together with them.

5. **Versioning and Releases:**
   - Use Semantic Versioning and store the canonical version in `VERSION`.
   - Update `CHANGELOG.md` for each release.
   - Tag releases as `v<version>` with an exact match to `VERSION`.
   - Run the release tests and artifact build before pushing a release tag.
   - Publish deterministic per-skill ZIP archives and `SHA256SUMS` through the GitHub Actions release workflow.

6. **Legal Compliance:**
   - Ensure code, skills, and generated templates adhere to all applicable US federal and state legal requirements for US deployments. Fix technical compliance gaps in code and flag required operational steps (such as registering a DMCA agent with the U.S. Copyright Office) to the user before launch.
   - When you notice code or a planned change that may violate European laws (such as GDPR or ePrivacy), warn the user clearly and log the finding in `TODO.md` under `Deferred work` (or the project's compliance log). Do not assume you should fix European-only issues automatically unless the user asks.
   - When auditing a codebase or touching signup, frontend assets, analytics, email, billing, or user uploads, check at minimum the 6 baseline legal risks documented in `docs/legal-compliance.md` (COPPA age gate, GDPR externally hosted Google Fonts, CIPA unconsented session replay input capture, CAN-SPAM unsubscribe link and physical postal address, California Automatic Renewal Law terms next to checkout, and DMCA registered designated agent for user uploads).

7. **Template Versioning and Updates:**
   - Run `python3 scripts/template_version.py check` at the start of a new task or session (the check is cached locally for 48 hours; pass `--force` to check upstream immediately).
   - If the status is `UP_TO_DATE`, `SKIPPED`, `SELF_REPO`, or `OFFLINE`, proceed with the user's task without interrupting them.
   - If the status is `UPDATE_AVAILABLE`, summarize the version change, changelog highlights, and affected files, and ask the user whether they want to pull in the updates now (`python3 scripts/template_version.py apply`), skip this version (`python3 scripts/template_version.py skip <version>`), or decide later.
   - Never overwrite project customizations or re-add files the project intentionally removed. Review any reported merge conflicts or manual-review files with the user before committing. See `docs/template-versioning.md`.

The `xurl` and `hf-cli` skills pair with Universal Agents bundled templates.
Keep their broker request formats and versioned command references synchronized with
`../universal-agents`, using `python -m scripts.sync_hub_cli_skills --check`
from that checkout. Authenticated operations use the broker; do not instruct
agents to copy Sealbox values into their own shell environments.

Use the existing `builtin:x_posting` capability for reviewed specialist X access.
Keep its X account (the person's own sign-in with `/link cli:x`, else the
team's account link only while the team shares X), attachment, and access to
`cli:x` separate; ask for missing X access with `request_access`. Each team
chooses per service whether its account is shared or private (`/accounts`); a
private service uses only each person's own account. In every skill, people set up a tool's
account with `/link <tool id>` (GitHub, Google and X sign-ins included);
`/auth` keeps only status, the team's sign-in apps (`team_client`) and the
password managers.

Keep the long-horizon runtime mapping aligned with automatic scheduled workers,
prospective tool readiness, and schedule-specific access approval. Preserve the
separate protected Objective work-session workflow.
During a message-contract drain, direct agents to finish held work or wait for
the restarted team, without spawning workers or repeating delegations.
Treat automatic-start eligibility as TeamLead-managed through bounded runtime
settings; retain operator control of explicit denies, the kill switch and limits.
Keep memory timers on the local MemReviewAgent scheduler and document the offline
upgrade for old TeamArchitect timers. Preserve queued review records; distinguish
them from claimed jobs, saved worker tasks, and pending NATS deliveries.
Access follows the work: workers keep no access of their own and each task gets
what TeamLead may hand on; TeamLead checks `list_my_access` and asks with
`request_access` (`hand_on=true` for what workers will use). There is no
`give_access`.
Keep review-batch continuation, actionable Inbox status and tool-returned workflow
links synchronized with Universal Agents' runtime mapping.

Keep the guidance on handing access to workers and correcting unfinished review
steps aligned with the runtime mapping. Preserve saved Inbox reviews across workflow-link errors
and use tool-returned workflow URLs instead of guessing runtime-skill docs pages.

The runtime mapping covers duplicate permission reviews resolved from existing
access. Continue from the verified current result without asking for another
approval or treating the resolution as new access or an expiry extension.

Keep the runtime mapping aligned with quiet recurring checks that preserve
conversation history, explicit follow-up response obligations, and the separate
built-in guidance and saved-workflow progress URLs.

Keep permission-review guidance aligned with the shared Inbox pending-review
records. Raw historical requests must not reopen completed owner decisions.

Keep abandoned-review guidance aligned with runtime retirement and
InternalImprovementAgent's metadata-only inspection and permission-checked archive
and purge tools. Preserve unknown outcomes, retention, live/saved-worker protection,
and explicit offline retirement; never recommend deleting timers or replaying
expired reviews to bypass upgrade checks.

Keep runtime inspection guidance aligned with paged schedule/review metadata and
bounded exact-ID detail reads. Do not prescribe Python environments for reading
routine inspection results or treat a pending-job page as the complete queue.

Keep task-backlog guidance aligned with the per-agent sections in Settings → Tasks.
Select the affected agent before purging its queue. Distinguish queue purge
from stopping all work, and preserve owner scope, cancellation history and schedules.
Treat a missing control reply as unconfirmed; inspect current state before retrying.
Keep stuck-task guidance aligned with the one-minute heartbeat refresh window
after a monitor pause. Check task history before claiming progress from a cleared
warning, and distinguish system maintenance from a person's request.

Keep `bw` authentication aligned with the broker's API-key login/unlock form
and `/auth bitwarden server` command. Never direct a person to enter a broker
container or paste an unlocked session in chat. Treat restart-based login as
pending until the broker confirms completion.

Keep access-denial guidance tied to the returned reason and next step. If an
access check could not run, report the operator repair step and wait for
restoration before checking again. Requesting permission cannot repair a service.

Keep Objective-linked heartbeat guidance tied to the launcher's person.
Use person-owned schedules for private recurring Objectives, recheck current
authority when applying saved profiles, and preserve existing Plan ownership
when creating an Objective from a task.
