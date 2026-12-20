# Contributing

This file holds the rules that apply to everything committed here. See
`README.md` for the catalog layout and `AGENTS.md` for skill maintenance rules.

## Personal details

This repository is public, and every tracked file ships in the release archives
and in every Universal Agents instance that clones the catalog. Git history keeps
old versions of every file, so removing a personal detail later means deleting
and recreating the repository. Keep these out of skills, references, tests,
examples, commit messages and commit metadata:

- Real names, nicknames, handles, email addresses, phone numbers and chat or
  account IDs of maintainers, users or their assistants, including the names
  people give their own assistant, bot, team, instance or company.
- Real domain names, server addresses, machine names, runner names, host
  accounts, hardware details and host folder paths from anyone's own setup.
- Real IDs from a running instance (schedule, task, run or message IDs) and
  copied chat messages, emails, reports or logs from a person's real work.

What to do instead:

- Use made-up placeholders: `exampleuser`, `example-owner`, `alice`, `bob`,
  `jordan`, the assistant name `Nova`, the company `Acme`; domains under
  `example.com`, `example.net` or `.test`; phone numbers in the `+1555` range;
  Telegram and Discord IDs such as `123456789` or `100200300`.
- Turn a real incident into a summary or a made-up equivalent.
- Commit with an anonymized email: your GitHub noreply address
  (`<id>+<login>@users.noreply.github.com`, shown at
  https://github.com/settings/emails). Any contributor may commit; the checks
  look only at the email, not the name. Use your login rather than your real
  name as `git config user.name`. Turn on GitHub's "Keep my email addresses
  private" and "Block command line pushes that expose my email" settings, so
  merges you make on github.com use the noreply address too.
- Organization and repository names in real addresses and the license holder
  are public by design and may stay.

### Automated checks

`scripts/check_personal_details.py` reports email addresses outside the
reserved example domains, phone numbers outside the fictional 555 ranges, home
folder paths with a real account name, and commit emails that are not
anonymized (GitHub noreply addresses and service mailboxes such as
`noreply@github.com` pass; names are not checked). It checks tracked files and
commits: the email, the message and every added line, including lines a later
commit deleted. It needs only Python 3.9+ and Git. It cannot recognize names,
handles, machine names or copied chats without listing them, so those still
depend on review.

- Turn on the Git hooks once in every clone:
  `git config core.hooksPath .githooks`. They check staged files and the
  commit email (pre-commit), the commit message (commit-msg), and every
  commit a push would upload (pre-push).
- The **Personal details** workflow runs the checker's tests, then checks
  tracked files and only the commits each push or pull request adds
  (`--github-event`). A manual run checks every commit, and so does a run
  whose starting commit is missing, such as after a force push, with a
  warning. Its log shows where a finding is but not the value.
- `.personal-details-allowlist` records this project's decisions: `text:`
  lines for real values that may appear and `account:` lines for made-up
  account names in example paths. It does not list who may commit.
  Fix a finding instead of adding it there.
- A detail that was already pushed stays in history after a new commit deletes
  it. Follow `docs/personal-details-cleanup.md`.

## Template versioning and updates

This repository tracks its template version in `.template-version.json` and
records upstream template changes in `TEMPLATE_CHANGELOG.md`. Check for updates
with `python3 scripts/template_version.py check` (cached every 48 hours; use
`--force` to check immediately) and apply approved updates with
`python3 scripts/template_version.py apply`. See `docs/template-versioning.md`
for details.
