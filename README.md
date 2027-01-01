# UA Skills (`ua-skills`)

A curated collection of modular, reusable, self-contained **Universal Agents (UA) Skills**. These skills stabilize agent execution with scoped procedures, decision points, checkpoints, recovery paths, and only the supporting resources required by the workflow.

---

## 🛠️ The Anatomy of a Skill

Each skill is structured under the `skills/` directory following a standardized blueprint:

```text
skills/skill-name/
├── SKILL.md (required)      # Contains YAML metadata and agent instructions
├── scripts/ (optional)      # Deterministic scripts (Python, Bash, etc.)
├── references/ (optional)   # Extra reference materials (schemas, policies, etc.)
└── assets/ (optional)       # Templates, boilerplate, and static resources
```

- **YAML Frontmatter:** Defined at the top of each `SKILL.md` to help the assistant locate and trigger the skill dynamically.
- **Progressive Disclosure:** Keeps the assistant's context window lean. Only basic metadata is loaded initially. Detailed instructions are loaded when the skill is active, and bundled resources are loaded or executed on-demand.

---

## 📚 Available Skills

Below is a summary of the skills currently available in this repository:

| Skill | Description |
| :--- | :--- |
| **`xurl`** | Publishes X text posts through the credential broker and checks the linked account. |
| **`hf-cli`** | Searches Hugging Face models/datasets and performs bounded brokered file transfers. |
| **`brave-search`** | Uses Brave Search API for independent-index web search, LLM grounding context, freshness filters, Goggles ranking, and provider comparison workflows. |
| **`build-project-room`** | Prepares gated project rooms for high-stakes, multi-source knowledge work from messy or conflicting source material. |
| **`coder-critic-team`** | Runs a supervised coder and critic pair from brief to reviewed pull request: plan review, checkpoint reviews across intent, correctness, security, scalability, modularity, complexity, concurrency, failure handling and testing, Turn-0 Layer-1/Layer-2 acceptance criteria with paired directional regret (`Regressed` > `Unsolved gap` > `Mastered`) tracking across checkpoints, lead rulings on maintained blockers, evidence rules for blocking critiques, readiness checks on the final checkpoint and the close, `cct.py verify` to run the brief's check commands, a measured trial of two independent plans before 10% of new runs (`references/alternatives.md`, `cct.py experiment`), default role model/fallback chains (coder: Gemini 4 Neon `high` -> Claude Opus 5.6 `high` -> ask; critic: Claude Opus 5.6 `high` -> Gemini 4 Neon `high` -> ask; orchestrator: Claude Opus 5.6 `high` -> Gemini 4 Neon `high` -> ask) and 20-minute stuck-thread relaunch recovery, a `project-review-process` review with one fix round, optional Critic Observer logging with an interactive 10-run GUARD fine-tuning proposal (`references/evolution.md`), and a statistics report shown in T3 Code, as a hosted page in Universal Agents or as a standalone page. It also fixes the findings of an earlier review on an existing pull request and re-checks each one, keeps Universal Agents tasks within their limit of five waits, and cleans up a run's worktree, branch and working files once its pull request is merged (`cct.py tidy`). |
| **`bw`** | Uses Bitwarden through brokered secure CLI actions and the login/unlock form, configures self-hosted servers with `/auth bitwarden server`, and searches credential metadata without revealing secrets. |
| **`crawl4ai`** | Coordinates MCP setup, account links and Inbox review, then uses Crawl4AI tools for rendered retrieval (including `crawl4ai_crawl` explicit wait fallbacks for late-loading JS-rendered SPAs such as public X posts when `crawl4ai_md` returns empty Markdown, and direct JSON-field reads of saved crawl artifacts), extraction, screenshots, PDFs, and crawl workflows. |
| **`long-horizon-plan-execution`** | Guides self-sustaining teams through goal contracts, independent Objective/Plan/Task lifecycles, evolving completion criteria, actionable-frontier planning, level-specific progress definitions, supervised replanning, selective alternatives, negotiated work sessions, adaptive OODA execution, recovery, and evidence-based closure. |
| **`gh`** | Uses GitHub from a terminal-only environment through `gh` or brokered secure CLI actions for repositories, issues, PRs, Actions, releases, search, and API calls. |
| **`gog`** | Uses Google Workspace through `gog` or brokered secure CLI actions for Gmail, Calendar, Drive, Docs, Sheets, Contacts, Admin, and related Google workflows, including durable OAuth publishing guidance, the primary manual web flow, renamed-account recovery, the `secure_cli` provider/action/params request format, decoded Gmail body, and attachment handling. |
| **`headless`** | Sets up, hardens, verifies, and updates headless macOS (Apple silicon), Linux (NixOS, Debian, Ubuntu, Fedora), and Windows (11 or Server 2025) machines over SSH with all credentials (passwords, SSH keys, passphrases, Tailscale auth keys, and CLI tokens) kept in a credential store, Tailscale strongly recommended and enabled by default, Universal Agents credential-store and broker/SSH boundary handling, and full T3 Code fleet integration (`t3`, `claude`, `codex`, `agy`, background service, and bidirectional linked environments). |
| **`markitdown`** | Handles URLs, HTML, JSON/XML, images, audio, archives, Outlook, YouTube, plugins, OCR-related workflows, and other conversion needs outside Universal Agents' bundled local AnyDoc format set. |
| **`searxng-search`** | Searches the web through a privacy-respecting SearXNG metasearch instance for web, news, image, video, and specialized queries. |
| **`single-page-site`** | Builds Universal Agents-styled single-page articles, comparisons, how-tos, and interactive apps with optional structured UI and follow-up chat. |
| **`skill-creator`** | Guides creation and iterative improvement of effective skills through concrete examples, reusable resources, progressive disclosure, packaging, `evals/cases.json` evaluation cases, `score_evals.py` baseline-vs-candidate scoring, and feedback. |
| **`systematic-debugging`** | Applies a four-phase debugging methodology with root cause analysis before fixes. |
| **`user-onboarding-guide`** | Guides early Universal Agents conversations with a warm opt-in tour of the team, sign-ins, the Inbox, schedules, objectives, memory, files and the Web Chat screen, then a menu of deeper and administrator-only topics, with remembered progress. |

The Web Chat screen tour covers **Run concurrently**, a setting of each chat
that lets the team lead work on its requests beside other work, including
schedules and Objective work set up there while it is on. The chat keeps its
conversation and history either way. Use **New Chat** for an empty
conversation and **Retry** for a failed send.

The Knowledge tour describes editable **Home** articles, the paginated
**All pages** directory and **All pages → Archived pages → Restore**. It explains that
publishing an archive proposal keeps the current page's text and details;
archive proposals have no **Edit, then publish** action.

The files step explains that files stay usable later in the same chat while
the team still stores them (**Settings → Team → File Retention** sets the
days), including files sent while a request runs and with an answer to a
question. Files from another chat, from before the update that keeps files
with a chat, or no longer stored are sent again.

The onboarding guide saves memory progress using the fact's `record_digest`.
The planning guide changes Objectives using `expected_version` and keeps task
controls within the current request. These instructions require a Universal
Agents version with those tool arguments and request checks.

---

## 🚀 Creating & Validating Skills

To create a new skill or validate an existing one, use the tooling provided by `skill-creator`:

### 1. Initialize a Skill

Run the initialization helper to create a concise procedural `SKILL.md` template:

```bash
python skills/skill-creator/scripts/init_skill.py <skill-name> --path skills/
```

Request only the resource directories the skill needs. Add unfinished examples
only when they will be replaced during the same authoring workflow:

```bash
python skills/skill-creator/scripts/init_skill.py <skill-name> --path skills/ \
  --resources scripts,references
python skills/skill-creator/scripts/init_skill.py <skill-name> --path skills/ \
  --resources references --examples
```

### 2. Validate a Skill

Check frontmatter, naming, directory identity, unfinished generated content, and
optional `evals/cases.json` test cases:

```bash
python skills/skill-creator/scripts/quick_validate.py skills/<skill-name>
```

### 3. Package a Skill

Generate a packaged ZIP file for distribution (`evals/` is validated first and
excluded from the archive):

```bash
python skills/skill-creator/scripts/package_skill.py skills/<skill-name>
```

### 4. Score Evaluation Runs

Compare saved baseline and candidate runs for a skill that defines
`evals/cases.json` (pass `--allow-scripts` only after reviewing any check
scripts):

```bash
python skills/skill-creator/scripts/score_evals.py skills/<skill-name> <results-dir> [--allow-scripts]
```

## 📦 Versioning & Releases

The repository uses [Semantic Versioning](https://semver.org/). The current
version is stored in `VERSION`, and notable changes are recorded in
`CHANGELOG.md`.

To prepare a release, update `VERSION` and `CHANGELOG.md`, then verify the
release artifacts locally:

```bash
python -m unittest discover -s tests -v
python scripts/build_release.py --tag v$(cat VERSION)
```

Pushes and pull requests are validated by GitHub Actions. Pushing the matching
`v<version>` tag starts the release workflow, which validates every skill and
publishes one deterministic ZIP archive per skill together with `SHA256SUMS`.
Re-running the workflow replaces the assets on the existing release instead of
creating a duplicate.

---

## 🎯 Guiding Principles

- **Important Decisions:** In `coder-critic-team`, explain important discoveries
  and decisions to the user promptly, with evidence, impact and viable choices
  where applicable. Ask before dependent work exceeds the authorized brief;
  continue independent authorized work and avoid repeated approval questions.
- **No Fixes Without Root Cause First:** When resolving bugs, developers and agents must trace the data flow to the original trigger and write a reproducing test case before attempting any fixes. Refer to Systematic Debugging for more details.
- **Procedural Anchoring:** Use concrete examples to capture the workflow, then retain the decisions, sequence, checks, and recovery guidance that make repeated execution reliable. Keep generic facts and copied manuals out of the entrypoint.
- **Behavioral Verification:** Compare observable task outcomes when materially revising a skill. Include similar-skill distractors and out-of-scope near-misses when routing quality matters; treat structural validation as a packaging gate rather than proof of skill quality.
- **Native Skill Review:** Use Universal Agents' built-in reviewed installation workflow for skill security checks. Preserve its required SkillSpector baseline, optional task-model assessment, digest-bound authority and broker-managed authentication; do not introduce a parallel installer skill in this catalog.
- **Documentation Sync:** Always update `README.md`, `CLAUDE.md`, and `AGENTS.md` whenever adding or modifying files or introducing new architecture patterns.
- **Credential Handling:** Skills that use credentials must instruct agents to check already hydrated CLI/runtime auth, environment variables, secret-file mounts, or credential stores before requesting new credentials. Agents must never ask users to paste secrets into chat; when new credentials are needed, direct users to the runtime credential collection form.
- **Authorization Wording:** In user-facing replies, name the concrete server,
  tool, agent, credential, or action. State what did not happen, why, and the next
  useful step when access is denied or an action fails. Keep attach, invoke,
  grant, lease, consumed, and revoke as internal terms unless the user asks for
  technical details.
- **Universal Agents Shell Handling:** Command-oriented skills must direct agents to the runtime `shell-execution-workflows` skill. Domain instructions should add only relevant command flags and policy caveats, leaving RTK selection, non-interactive execution, timeouts, working directories, result interpretation, credentialed CLI blocking, and loopback blocking to the shared runtime contract.
- **OODA Governance Sync:** Keep normative requirements in `long-horizon-plan-execution` synchronized with `ua-architecture/docs/SOP-OODA-Loop.md`, including actionability by Plan branch, progress definitions at each planning level, and higher-order or human control of material replanning. Allow faster skill-only refinement of examples, templates, routing instructions, and operational heuristics only when it does not weaken or redefine the canonical SOP. Keep the skill identical to the copy Universal Agents ships in `custom_agents/skill_templates/long-horizon-plan-execution`, and name only tools, commands and records that exist in current Universal Agents code.
- **Objective Work Sessions:** Keep the skill's Universal Agents runtime mapping aligned with opt-in activation, built-in and private profile selection, exact custom-profile acceptance, safe-yield, and checkpoint behavior without treating the skill as authority.
- **Evaluated Alternatives:** Keep bounded solution variation discretionary, advisory, and separate from workspace isolation, effect authorization, integration, and final verification.
- **Durable Lessons:** Keep the long-horizon runtime mapping aligned with knowledge search, pages and notes. Preserve review of team contributions made for a person.
- **Document Conversion Boundaries:** Prefer the bundled local Rust AnyDoc skill
  for its supported Office, OpenDocument, RTF, EPUB, CSV, and text-based PDF
  formats. Keep `markitdown` focused on broader formats, URLs, plugins, and OCR-
  related workflows, and never hide a converter change behind a fallback.

## 🔒 Personal Details

This repository is public, and every tracked file ships in the release archives
and in every Universal Agents instance that clones the catalog. Read
[`CONTRIBUTING.md`](CONTRIBUTING.md) ("Personal details") before contributing:
it lists what stays out of skills, references, tests, examples and commit
metadata, which made-up placeholders to use, and the checks that enforce it.
The allowlist covers reviewed GitHub noreply identities for commits and web merges.

---

## 📄 License

This repository is licensed under the MIT License. Copyright (c) 2026 Enzimo.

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
During a message-contract drain, finish held work or wait for the restarted
team; starting workers or repeating delegations does not resolve the mismatch.
Treat automatic-start eligibility as TeamLead-managed through bounded runtime
settings; retain operator control of explicit denies, the kill switch and limits.
The runtime mapping runs memory timers locally with MemReviewAgent and documents
the offline upgrade for old TeamArchitect timers. Queued review records survive
the upgrade; claimed reviews and saved worker tasks require outcome checks first.
The mapping also checks saved approval outcomes before proposing repairs.
It also keeps review batches on one task and distinguishes missing review items
from decisions still awaiting the user.

Keep the guidance on handing access to workers and correcting unfinished review
steps aligned with the runtime mapping. Preserve saved Inbox reviews across workflow-link errors
and use tool-returned workflow URLs instead of guessing runtime-skill docs pages.

The runtime mapping covers access requests answered from access the agent
already holds (`already_held`). Continue from the verified current result
without asking again or treating it as new access or a longer expiry.

Keep the runtime mapping aligned with quiet recurring checks that preserve
conversation history, explicit follow-up response obligations, and the separate
built-in guidance and saved-workflow progress URLs.

Keep access-request guidance aligned with the Inbox: a request waits there until
a person decides, and a decided request is never asked again.

The long-horizon runtime mapping also covers abandoned memory-review claims:
explicit offline retirement, retained unknown outcomes, and InternalImprovementAgent
cleanup with access checks and retention.

The long-horizon runtime mapping includes bounded schedule and memory-review
inspection: use summaries for discovery and exact IDs for paged source details.

Task-backlog recovery uses owner-scoped Settings task controls. Queue purge keeps
current work; `/stop all` cancels it too. Both retain future schedules and history.
After a control timeout, inspect current task state before retrying cancellation.
After host sleep, allow the runtime's one-minute heartbeat refresh window before
diagnosing a stopped worker. A cleared warning does not prove task progress;
inspect task history and distinguish system maintenance from a person's request.
Bounded Objective sessions close their Tasks after checkpointing; remaining plan
work belongs to later sessions. Before telling the owner to approve something in
the Inbox, confirm that a real access request or staged change is waiting there.

For session-completion verification failures, inspect the saved policy and schedule
link, preserve checkpoints, and explicitly resume a blocked Objective after repair.


Task-backlog guidance uses Settings → Tasks to inspect work grouped by running
agent. **Purge this queue** applies to the selected agent's queued and waiting work
and preserves current work. /stop continues to inspect the TeamLead task trees.

Access-denial guidance distinguishes missing permission from an access check
that could not run. Follow the returned repair step for service failures;
request permission only for a confirmed lack of access.

Objective-linked heartbeat items follow their Objective's ownership. Shared
heartbeats keep the launcher's person; use a person-owned schedule for private
recurring Objectives. Applying a saved work profile requires current authority,
and creating an Objective must preserve existing Plan ownership.
