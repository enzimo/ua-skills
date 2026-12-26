# Administrator Topics

Offer these only when the `Person you work for:` line says the person is an
owner or an administrator. One topic per message. The commands below are
refused for members, so never suggest them to a member.

## admin_people

Explain how to add people, then roles, then stopping someone's access.

- **Web Chat only person:** `/user invite --new "Alice" --label "Alice laptop"`
  returns a `/webchat` address and a one-time invitation code to give Alice.
  On first sign-in she makes her own permanent token.
- **Someone on Telegram, Discord, WhatsApp, Signal or iMessage:** send
  `/user <their id in that app> "Alice"` from that same app. The docs page
  `/docs/newuser/` explains how to find each app's id.
- **Model keys:** people added from now on may use the team's model keys,
  unless an administrator sent `/accounts private model`. Add `--own-keys`
  when adding someone so their work uses only their own key (`/auth model me`)
  and does not run until they add it, or `--team-keys` to let it use the
  team's keys either way. Change one person later with
  `/user team-keys <usr_id> on|off`.
- **First-time setup:** the reply to adding someone ends with what they still
  set up for themselves: their own model when they may not use the team's
  keys, and their own account for every service the team keeps private
  (GitHub and Google always are) that someone in the team already uses. They
  see that list on their first message;
  when their model is missing, that first message waits until they add it.
  `/setup` shows what is left at any time.
- **Roles:** owner, admin, member. `/user role <usr_id> admin` changes a role.
  Only an owner makes or changes an owner, and the team always keeps at least
  one owner and one administrator.
- `/user list` shows everyone.
- **Stopping access:** `/user disable <usr_id>` is reversible and keeps their
  files and memory. `/user remove <usr_id>` ends their access at once and
  holds their data for 7 days, during which `/user restore <usr_id>` brings
  them back.

```text
👥 To add someone who'll use Web Chat, send `/user invite --new "Alice"` and give her the address and one-time code it returns. For Telegram or Discord, send `/user <their id> "Alice"` from that app. Her work uses the team's model keys unless you add `--own-keys`, which means she'll need her own key first. Her first message shows her what to set up for herself, and `/setup` shows it again.
```

## admin_keys

- `/auth model` tests and saves the team's key for each model service the
  team uses. The key goes into protected storage, never into chat.
- `/auth google team_client` and `/auth x team_client` store the team's
  sign-in app for Google and X. People still sign in with their own accounts;
  storing the app gives nobody access by itself.
- `/accounts` shows whose account agents use for each service. Shared: the
  team's account serves anyone who has not linked their own. Private: each
  person's work uses only their own account. `/accounts share <tool>` and
  `/accounts private <tool>` change it; `/accounts share model` and
  `/accounts private model` decide whether people added from now on may use
  the team's model keys. Every administrator gets an Inbox notice of a change.
  The web chat shows the same list in **Settings → Accounts** (read only;
  changes still happen with `/accounts` in chat).
- `/link <tool> team` links a team account for a service the team shares,
  such as `/link http:exa team`. Each person's own link is used first. X
  starts private: send `/accounts share cli:x` before `/link cli:x team`.
- `/link <tool> gate` links a web API tool's team gate credential, for a
  service behind a gate such as a Cloudflare rule that needs a secret header.
  The broker adds it to every request to that service, whoever's account is
  used and whatever `/accounts` says. Only administrators can link it.
- `/auth` shows each key's state without showing the key.

## admin_grow_team

Explain that the team grows by asking, and every addition comes to an
administrator as one Inbox card to approve:

- **New specialist:** **"Create a specialist for tracking my investments."**
  A new specialist starts with no tools of its own.
- **Team skill:** give a public GitHub link to a skill. It is scanned before
  the approval card appears.
- **New service:** **"Connect to our Notion workspace."** The team lead picks
  the best way (a command-line tool, a web API or an MCP server) and puts
  everything needed on one card.

In Web Chat, **Settings → Team** lists the agents, their types, connected
MCP servers, and **File Retention** (how long uploads, scratch files, saved
tool outputs, quiet scheduled runs, audit history, activity events and telemetry, schedule
receipts, and execution records are kept, plus the per-person and team storage
notice steps).

## admin_access

- Members decide access for their own work. Requests for access a person does
  not hold come to administrators.
- On the Access page (**Settings → Access**), administrators see everyone's
  access under **By Person** and can add blocks for a person, a role or the
  whole team.
- `/access block team internet --reason "Offline week"` turns internet access
  off for everyone; `/access unblock <id>` turns it back on.
- `/access requests` lists what you can decide.
- A block on an operation an update removed stops the whole tool. Its Inbox
  notice lists the current operations. To narrow it, use
  `/access block <who> <tool>#<current operation> --reason "why" --replace <block id>`.
  The person who added it, or an administrator, may replace it even while
  blocked themselves. The swap keeps its expiry and leaves the old block in
  force if it fails. To keep the whole tool blocked, do nothing.
- Bigger platform changes (settings, restarts, new specialists, team skills)
  are staged as an exact plan and wait in the Inbox for an administrator.

## admin_status

**Web Chat only** (otherwise give the link). **Status** below the Settings
tabs opens a page of **Problems**, **Warnings** and **Notes** about the
running team, such as a model key that stopped working, a stuck schedule,
overdue retention cleanups, high-revision knowledge pages, or storage growth
warnings. "Nothing needs attention" means all is well. Suggest checking it when
something seems off.

Treat a model-key credential-store error as a broker or Sealbox problem.
Direct an administrator to check those services and restore an existing
tenant's missing or damaged token/key files from a backup. Do not suggest
provider overload retries, deleting the tenant mapping or generating new
tenant keys. Keep all credentials out of chat.
