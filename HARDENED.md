# Hardened fork

This is a fork of [mike-tih/icloud-mcp](https://github.com/mike-tih/icloud-mcp) that is
meant to be reachable by Claude's hosted connectors. The `hardened` branch carries a
small set of patches on top of upstream `main`. Each patch is one commit, so rebasing
onto new upstream releases stays straightforward.

## What the patches change

| Commit | Change | Why |
| - | - | - |
| Remove destructive tools | `email_move`, `email_delete`, `calendar_delete_event`, `contacts_create`, `contacts_update`, `contacts_delete` are gone, along with their backing code | Nothing here can delete, move or overwrite data |
| Remove every outbound mail path | `email_send`, all SMTP code and iTIP invitations are gone. Events can't get attendees, and events that already have attendees or an organizer can't be updated. Drafts can't attach local files | A prompt-injected agent has no way to send anything to anyone. iCloud's server-side scheduling would otherwise email changes to existing attendees |
| Credentials from env only; strong token | The `X-Apple-*` header and HTTP Basic credential paths are gone. HTTP mode refuses to start without `MCP_AUTH_TOKEN` (32+ chars) | A request can't switch the account. The endpoint is never open |
| Untrusted content marking | Email bodies come back wrapped in `<untrusted_email_content>` (embedded tags are defanged). Listings are capped at 100 | Helps the model treat mail as data, and bounds output size |
| uv, pinned image, CI/CD | Multi-stage `Dockerfile` using `uv sync --locked`, digest-pinned bases, non-root UID 3020, no curl. Ruff (including `S` security and `B` bugbear rules), pytest and zizmor gate every change. Renovate keeps everything current | Reproducible, minimal, continuously patched image |

## Remaining tools

Reading: `email_list_folders`, `email_list_messages`, `email_search`, `email_get_message`,
`email_get_messages`, `email_get_attachment`, `calendar_list_calendars`,
`calendar_list_events`, `calendar_search_events`, `calendar_list_subscriptions`,
`calendar_list_subscribed_events`, `contacts_list`, `contacts_search`, `contacts_get`.

Writing: `email_save_draft`, `email_mark_read`, `email_mark_unread`,
`calendar_create_event`, `calendar_update_event`.

The deployment's gateway also has its own tool allowlist, which further narrows this
list (for example, it denies `email_get_attachment` and the mark-read tools).

## Images and versions

`ci.yml` gates every PR and push (tests plus an image build) but publishes nothing.
`release.yml` runs daily at 15:00 UTC (GitHub often starts it hours late). If
`hardened` has unreleased commits and `ci` passed on its HEAD, it publishes
`ghcr.io/mcmehrtens/icloud-mcp` with the tags below. Otherwise it skips. So a day of
small changes ships as one release, and an unchanged day ships nothing. Run it by
hand with `gh workflow run release.yml`.

| Tag | Moves? | Use |
| - | - | - |
| `:1` | Yes, to every new 1.x.y | **Pin this on the NAS.** Pull and redeploy to update |
| `:1.0` | Yes, to every new 1.0.y | |
| `:1.0.7` | No | Rollback target |
| `:sha-<commit>` | No | Exact build |

`MAJOR.MINOR` comes from `HARDENED_VERSION`, and `PATCH` increments automatically
(git tag `v1.0.7`, created after the image is pushed). Bump `HARDENED_VERSION` to `2.0` only for a change that needs the
deployment to change too, such as a new required env var or a renamed or removed tool
the gateway allowlist refers to. The NAS then stays on `:1` until you move it.

## Dependency updates (Renovate)

Renovate is self-hosted (`.github/workflows/renovate.yaml`, hourly and on every push to
`hardened`) and uses
a GitHub App token, so its PRs trigger the gating CI. `renovate.json` covers Python
dependencies (`uv.lock`), Dockerfile base images (digest-pinned), the actionlint image
in `scripts/verify.sh` and GitHub Actions (SHA-pinned):

- Nothing is adopted until it's **3 days old**. `[tool.uv] exclude-newer = "3 days"`
  enforces the same cooldown for a manual `uv lock`. Security fixes also wait 3 days,
  because the lock can't resolve anything newer. For an urgent one, run
  `uv lock --upgrade-package <pkg> --exclude-newer-package <pkg>=<timestamp>` by hand.
- **Patch, minor and digest** updates automerge once CI is green, and go out in that
  day's release.
- **Major** updates, and a Python minor (3.13 to 3.14), open a PR labelled
  `needs-review` and wait for a human or an LLM.
- **GitHub Actions** come in one grouped PR, labelled `needs-allowlist`,
  and never automerge. The Actions allowlist pins exact SHAs, so the PR fails with
  `startup_failure` until you add its new SHAs (then drop the old ones after merging).
- `uv.lock` maintenance (refreshing transitive dependencies) can run on any Renovate run
  and automerges.
- **Timing:** the workflow runs on every push to `hardened`, so each merge (automerges
  included) reruns it at once and the PRs left behind get rebased right away. Renovate
  skips that rebase when it would not change the branch's files (a lock file maintenance
  PR that already holds a sibling's bump), which left such a PR behind and blocked for
  good (#72), so a step before Renovate puts the `rebase` label on every automerge PR
  that is behind, and Renovate then rebases it regardless. It is also
  scheduled hourly, though GitHub starts only about 3 of those runs a day, at random
  times. Dependency Dashboard and PR checkboxes act on the next run. New branches and PRs open whenever an update has
  passed the 3-day cooldown; there is no time window (a 2-hour one, tried in November
  2026, was hit about one day in four). Nothing is tied to a weekday. There is no cap on
  open PRs or PRs per hour.
- **So an open PR always needs you:** a review (`needs-review`, upstream sync), an
  allowlist change (`needs-allowlist`), or a failed CI run on an automerge PR.
- **Email:** `reviewers` requests your review on every Renovate PR that won't
  automerge, and on an automerge PR only once its checks fail (Renovate's default
  for automerge PRs). A review request is a *participating* notification, so it
  emails you; PRs that merge themselves stay silent. Needs github.com/settings/notifications
  → Participating → Email, and this repo's Watch set to *Participating and @mentions*.
  Upstream-sync PRs are opened by the workflow, not Renovate, so they don't request
  a review; they do open an issue on conflict.

## Upstream sync

`.github/workflows/upstream-sync.yml` checks
[mike-tih/icloud-mcp](https://github.com/mike-tih/icloud-mcp) daily (scheduled for 13:37 UTC; GitHub often starts it 10–15 h late):

- It applies upstream's changes since the last sync onto `hardened` as **one commit** on
  `sync/upstream`, runs ruff and the tests, and opens a PR into `hardened`. It never
  merges on its own.
- `hardened` requires signed commits and upstream's are unsigned, so upstream's history
  isn't merged in. `UPSTREAM_SYNCED` records the last upstream commit brought in, and
  each sync is a 3-way merge from there (`git merge-tree --merge-base`). The commit is
  created through the GitHub API with the Renovate app's token, so GitHub signs it. Its
  message lists each upstream commit (SHA, subject, author) and credits upstream's
  authors with `Co-authored-by` trailers.
- On a merge conflict it opens an issue instead.
- Upstream code is untrusted until reviewed, so it runs only in a job with a read-only
  token. The job that creates the commit and opens the PR runs no repository code: it
  rebuilds the tested commit through the API and fails unless the tree matches and
  GitHub reports the commit as verified.

Before merging a sync PR, look for new tools, anything touching `smtplib`, credentials
or URLs, and check the gateway allowlist still matches. The tests
`test_nothing_can_send_mail`, `test_destructive_tools_are_gone` and
`test_contacts_are_read_only` fail if upstream reintroduces those paths. Then
**squash-merge it** like any other PR. If `hardened` has moved since, click "Update
branch" (or let the next daily run rebuild it) and wait for CI.

To sync by hand (after a conflict issue), on a branch off `hardened`:

```sh
git fetch upstream
synced="$(cat UPSTREAM_SYNCED)"
git log --oneline "$synced..upstream/main"                    # what's new
git diff "$synced" upstream/main -- src                       # review it
git diff --binary --full-index "$synced" upstream/main | git apply -3   # resolve conflicts
git rev-parse upstream/main > UPSTREAM_SYNCED
uv lock && uv run ruff check . && uv run pytest -q
git add -A && git commit -S                                   # list upstream's commits in the message
```

Push the branch, open a PR, close the conflict issue.

## Alerts when automation stops

GitHub can stop running a repository's workflows without telling anyone (it did here on
2026-11-22 and 2026-12-20), and then nothing fails, because nothing runs. So
each scheduled workflow pings [Healthchecks.io](https://healthchecks.io) when it
succeeds, and Healthchecks.io emails when the pings stop:

| Check (slug) | Pinged when |
| - | - |
| `icloud-mcp-renovate` | Renovate finished |
| `icloud-mcp-upstream-sync` | No sync job failed (a conflict counts: it opens an issue) |
| `icloud-mcp-release` | `hardened` is released. Not when a release was skipped because `ci` isn't green |

Each check uses a **1 day** period and **1 day** grace, so it alerts after two days of
silence. GitHub starts the daily runs up to 15 h late, so a shorter limit would raise
false alarms. A ping that can't be sent only logs a warning in the run.

When an alert arrives, open the repository's **Actions tab** (not Settings → Actions). If
GitHub has blocked workflows, the button to enable them is there, and nowhere else: the
settings page and the API still say Actions is enabled, while starting a run fails with
`HTTP 422: Actions has been disabled for this repository`. If there's no such button,
look for failed runs.

## Local checks mirror CI

`scripts/verify.sh` is the single definition of the gates: `uv sync --locked`, ruff
(including `S` security and `B` bugbear rules), pytest, zizmor and actionlint. CI's
`test` job runs it as is, and the `pre-push` hook runs it with `--image` (adding the
Docker build that CI's `image` job does). If a push gets past the hook, CI passes too.

- `pre-commit` (the lint-staged equivalent) runs `ruff check --fix` on staged Python
  files and re-stages them. A file that also has unstaged edits is only checked. It
  also runs zizmor and actionlint when a workflow file is staged, and checks that
  staged JSON parses.
- Formatting isn't enforced: upstream isn't ruff-formatted, and reformatting its
  files would conflict on every upstream merge.
- The hooks need Docker running (for actionlint and the image build) and are enabled
  per clone:

  ```sh
  git config core.hooksPath .githooks
  ```

## One-time GitHub setup

1. **Renovate app:** install the existing Renovate GitHub App (the one mehrtens.com
   uses) on this repository, and add its `RENOVATE_CLIENT_ID` and
   `RENOVATE_APP_PRIVATE_KEY` as repository secrets. `upstream-sync` uses the same app
   token so its PR triggers CI. Each workflow scopes the token to the permissions it
   needs.
2. **Actions allowlist:** Settings → Actions → allow only selected actions, with
   SHA pinning required. Allowlist exactly:

   ```text
   actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
   actions/create-github-app-token@acaece7d8da19e4b5d04e168913c70a76932682e
   actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333
   actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
   astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951
   docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc
   docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550
   docker/metadata-action@dc802804100637a589fabce1cb79ff13a1411302
   docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069
   renovatebot/github-action@6207c0d561960041bfbfef7521f6603c895b286a
   ```

   Default workflow token: **read repository contents**.
3. **Ruleset on `hardened`:** block deletion and force pushes; require a pull request
   (squash or merge, no approvals, conversations resolved); require the `test` and
   `image` checks from `ci` (Renovate's automerge waits on them) with branches **up to
   date** before merging; require **signed commits** and **linear history**. No bypass.
   CodeQL (default setup, extended suite) reports on every PR but doesn't block
   merging: only what `scripts/verify.sh` (and so the pre-push hook) checks may gate a
   merge, so a push that passes locally passes remotely. A second
   ruleset, `tags`, blocks updating or deleting any tag (`release.yml` still creates
   them), so a published `vX.Y.Z` never moves off the commit its image was built from.
   In Settings → General, allow **squash merging only** and enable **Allow auto-merge**.
4. **Healthchecks.io:** in a project there, create the three checks listed under
   "Alerts when automation stops" with exactly those slugs, and add the project's ping
   key as the repository secret `HEALTHCHECKS_PING_KEY`.
5. **Package visibility:** after the first image is published, go to Packages →
   `icloud-mcp` and make it **public** (it contains no secrets), so the NAS can pull
   it without a token.
