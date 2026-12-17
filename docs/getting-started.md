# Getting started: a fleet of your own

What haku's fleet does, in the order you would build it, with the `fleet` command where it
helps. It is written for the next person, from the fleet's own German
guide of 2026-10-27, and it says plainly where the kit still stops. Status: 2026-10-30 evening,
fleet PLANS 13 stage 3 complete, stage 4 running.

## What a fleet is

A set of Claude Code bots that work on your GitHub projects while you are away, and one file
that says who may do what. Two bots per project:

- the **plan bot** sorts issues, writes issues with acceptance criteria, sets the label
  `ready`, keeps roadmap and docs, reviews the dev bot's pull requests. You talk to it in an
  interactive session.
- the **dev bot** builds `ready` issues, one pull request per issue, in headless rounds
  (`claude -p` from a systemd timer every 20 minutes, a fresh context per round). It answers
  red CI and reviews. It never merges: you do.

Each bot is its own Unix account on a machine that is always on, with its own GitHub App as
its identity. Later a **guard** per machine (a bot that keeps the house rules, checks the
machine read-only every hour and tells you what is urgent) and a **page** that shows the fleet.

Three principles hold it together:

1. **GitHub is the state.** What is pending is in labels, pull requests and reviews, not in a
   conversation. Every round reads it afresh.
2. **Hand-over only through `ready`**, and only when you or the project's plan bot set it. The
   dev bot checks who set the label before it builds.
3. **The fence is GitHub, not the prompt.** A ruleset on the default branch (pull request and
   review required, no bypass for Apps) keeps a bot off `main` whatever the model tries.

## What the kit does today, and what it does not

| You need | Where it is |
|---|---|
| one file with every fact about the fleet | `fleet.toml`, this kit; `fleet check` validates it |
| the per-bot configuration the round scripts read | `fleet render`, `fleet apply conf` (`/etc/fleet/bots/<account>.conf`) |
| the account lists a machine's own install script reads | `fleet apply lists` (`/etc/fleet/lists.sh`) |
| labels and the ruleset in each repository | `fleet labels`, `fleet ruleset` (compare, `--apply` writes) |
| a new project or bot in the file, and the steps that remain by hand | `fleet add-project`, `fleet add-bot` |
| a daily check of GitHub and the machine against the file | `fleet doctor` |
| the bots' Unix accounts (and an agent's own, when its `account` is its name), homes, scratch directories, the inboxes with their ACLs | `fleet apply accounts`, `fleet apply inbox` (arch family, root; NixOS declares them in its module) |
| the round scripts `bot-round`, `bot-review`, the token helper `fleet-token`, the units and timers | `fleet apply rounds` installs the kit's own (`src/fleet_kit/data`, MIT, from haku's fleet) root-owned and enables the timers |
| the page: the collector, the frame and its looks, the unit and timer | `fleet collect` writes the JSON, `fleet apply page` installs page and timer (step 7), `fleet status` prints the lists in a shell |

So the kit carries the register, the GitHub side, the machine side and the page of a fleet;
what stays outside is a machine's own (ssh keys, sudoers, deploy wrappers).

## Prerequisites

- A Linux machine that stays on (a workstation, a small server), with systemd, git, tmux,
  `gh`, Python 3.11 or newer, and Claude Code (`claude`).
- A Claude subscription with Claude Code, or an API key. A dev round on Sonnet costs cents
  to half a dollar, Opus three to five times that; a project on a 20-minute timer costs one
  or two dollars on a busy day and almost nothing on an empty one, because a round without
  work ends at once.
- A GitHub account with the project repository. Private repositories work; the bots get
  access through GitHub Apps, not through your account.

Install the kit:

    git clone https://github.com/haku767/fleet-kit
    cd fleet-kit && python3 -m venv ~/.local/share/fleet-kit && ~/.local/share/fleet-kit/bin/pip install .
    ln -s ~/.local/share/fleet-kit/bin/fleet ~/.local/bin/fleet

or run it in place with `PYTHONPATH=src python3 -m fleet_kit ...`. Standard library only.

## Step 1: the file

Copy [`examples/minimal.toml`](../examples/minimal.toml) to `fleet.toml` and make it yours:
the owner login, the machine (`role = "bots"`, `family = "arch"` for any non-NixOS Linux,
`home_root`, `scratch_root` for build output), a stack with the project's test command and
the commands the dev bot may run, the project with its repository and its two bots. Then

    fleet check fleet.toml

Facts only, never a key, a token or a login: `fleet check` refuses a file that looks like it
holds one. Keep the file in a repository of its own (haku's is `haku767/fleet`, together with
the plans) so that every change is a commit.

## Step 2: GitHub

The bots act as **GitHub Apps** (no second account: GitHub allows one machine account per
person, none registered by bots; an App is free, has its own name, rights per repository
and tokens that expire after an hour). Two per fleet are enough, made once by hand on
GitHub, Settings > Developer settings > GitHub Apps, and named in the file as `[apps] dev`
and `review`:

1. New GitHub App `<owner>-fleet-dev`, webhook off. Repository permissions: Contents
   read/write, Issues read/write, Pull requests read/write, Metadata read, Checks read,
   Actions read. The dev bots write with it.
2. New GitHub App `<owner>-fleet-review`, the same but Contents read. The reviewer and the
   plan bots comment, label and approve with it; two Apps because GitHub lets no author
   approve its own pull request.
3. For each: generate a private key (the `.pem`), note the App ID, install the App on your
   account for **all repositories**. A new project then needs no step here at all.
4. On the machine the keys go to the token service, not to the bots: `/var/lib/fleet/apps/
   <slug>/app-id` and `app.pem` (owner `fleet`, mode 600; `fleet apply accounts` makes the
   account, `fleet apply rounds` installs and enables `fleet-tokend`, `--start` or `systemctl
   start fleet-tokend` once the keys are there). From then on `fleet-token` in any bot account
   asks the socket and gets a token for its own project and role only.
   An account of the worker pool (`workers = 2` on the machine: `worker-1`, `worker-2`; the kit
   does not make these accounts yet) is served by assignment instead: whoever hands out the
   work writes, as the account `fleet`, `/var/lib/fleet/assignments/worker-1.json` with
   `{"worker": "worker-1", "project": "myapp", "role": "dev", "since": "2026-01-31T12:00:00Z"}`,
   and `fleet-token` in that account gets the token of that project and role (`dev` and
   `deploy` write, `review` and `test` comment) until the file is gone or says something else.

One App per bot (`app = ` in the bot's table, named `<owner>-<bot>`, installed on the
project's repository only) still works and is what `fleet add-project` printed before.

Then the repository:

    fleet labels myapp fleet.toml            # compares; add --apply to create and change
    fleet ruleset myapp fleet.toml --apply   # when the project has `reviews = 1`; admin rights

The labels are the fleet's convention: `ready` (hand-over), `needs-haku` (a bot stopped,
you decide; the name is still haku's in the scripts), `next`, `live` (a human is on it, bots
keep off), `size:S/M/L` (the plan bot estimates; S and no label build on Sonnet, M and L on
Opus), `bot:<name>` per bot. The ruleset `main-rule` is the fence: no deletion, no force
push, a pull request with one approving review.

CI, if the project has tests: a workflow on pull requests, so the reviewer reads the result
instead of building. Without CI the dev bot names in the pull request what it ran (`ci =
"no"` in the file puts that sentence into its prompt).

## Step 3: the machine

One Unix account per bot (and one for the fleet's reviewer), home under `home_root/<account>`
(mode 0750), no sudo, no ssh from outside; in it the project's clone, `~/.config/fleet/app-id`
(one line) and `app.pem` (mode 600) of the App it uses when the fleet has no token service, `~/.claude` with the login (`sudo -u <bot> claude`, sign in once), `work/` for the dev
bot's worktrees, `log/`. `loginctl enable-linger <bot>` so its timers run without a login.
Why not everything under your user: then every bot reads every key and can kill every other
bot; with own accounts the kernel keeps them apart and every log line, commit and file says
who it was.

The kit does that, as root, idempotent, each with `--dry-run` first:

    sudo fleet apply accounts fleet.toml   # agents group and directory, an account per bot, home 750, linger, ~/agents, scratch
    sudo fleet apply inbox fleet.toml      # /srv/agents/inbox/<name>/ per bot, 1730, done/, the admin's ACL
    sudo fleet apply lists fleet.toml      # /etc/fleet/lists.sh: bots, round_bots, review_bots, paused_bots
    sudo fleet apply conf fleet.toml       # /etc/fleet/bots/<account>.conf, one per bot

`[machines.<m>] admin = "<login>"` names you: in the agents group and every bot's group, with
rights on every inbox. What a machine needs beyond that (the bots' ssh keys, sudoers for `bot
<name>`, deploy wrappers) is a short script of your own; haku's is twenty lines per item.

A `.conf` is POSIX sh the round scripts source: `kind`, `project`, `repo`, `app`, `trusted`
(who may set `ready`: you, the plan bot's App, `ready_also`), `test_cmd`, `allow`, the
environment. Root writes it, the scripts refuse a file anyone else could write, so the allow
list is a fence too. `fleet render` shows all of it without root.

## Step 4: the plan bot

A tmux session as the bot (`sudo -u myapp-plan tmux new -s plan claude`) in which you talk to
it. Its role is in the account's `~/CLAUDE.md`, short: sort issues and comments; turn wishes
into issues with acceptance criteria ("done when: ..." as a list); estimate `size:*`; set
`ready` when an issue is clear, `next` for order; keep roadmap and user docs through pull
requests; no code, no build, no deploy, nothing on the running system; decisions into files
or issues, never only into the conversation.

That is enough for week one: you talk to the plan bot, it writes the issues, you set `ready`,
then comes the dev bot.

## Step 5: the dev bot in rounds

`bot-round` (the kit's; `sudo fleet apply rounds fleet.toml` installs it root-owned in
`/usr/local/bin` with `bot-review`, `fleet-token` and the units, and enables the timers) runs
as the bot from a systemd timer every 20 minutes. A round, in this order:

1. **Clean up**: remove worktrees in `work/` whose pull request is merged or closed.
2. **Fix round**, when an open pull request has red checks or the last review asks for
   changes: `claude -p` in the worktree with the review and the CI log, "fix it and push".
   Once per head for checks, once per review, at most three per pull request; then
   `needs-haku`.
3. **Next issue**, when fewer than N worktrees are open (N=1 at first; haku runs 2): the
   `ready` issues without `live`, `next` first, else the lowest number. Before that, who set
   `ready`:

       gh api repos/$repo/issues/$n/timeline --paginate \
         --jq '[.[] | select(.event=="labeled" and .label.name=="ready")] | last | .actor.login'

   Expected: one of `trusted` from the `.conf`. Anyone else: do not build, comment.
4. **Build**: `git worktree add work/$n -b myapp-dev/issue-$n origin/main`, then `claude -p`
   with a fixed prompt (read the issue, meet the acceptance criteria, run `test_cmd`, commit
   with the `Agent:` trailer, push, `gh pr create` with "Closes #n"), the model by size label,
   `--allowedTools` from `allow`, `--max-turns`, `--max-budget-usd`, `timeout 2h` around it.
5. **Stop instead of repeat**: a round without a pull request counts as an attempt; after
   the second, a comment on the issue, `needs-haku`, the worktree stays for you.

The unit is a template (`bot-round@.service`, `User=%i`), the timer `OnUnitActiveSec=20min`:
`systemctl enable --now bot-round@myapp-dev.timer`. Every round appends a line to the status
log the page reads. Run the first rounds by hand (`sudo -u myapp-dev bot-round`), read the
log, adjust prompt and allow list in `fleet.toml`, `fleet apply conf`, then the timer.

## Step 6: the reviewer in rounds

The same pattern as `bot-review`, as the plan bot, timer every 20 minutes, offset: the oldest
open pull request of the dev bot that closes an issue, not a draft, checks finished, no
review of the plan bot on this head yet. A detached checkout, `claude -p` reads issue, diff,
earlier reviews and CI and writes `review.md` with a verdict line; **the script posts the
review** through the plan App's API, the model never writes to GitHub itself. APPROVE only
with green checks. At most three review rounds per pull request, then `needs-haku`.

You merge what is approved. That is all of your part, and that is why the setup pays.

## Step 7: the page

One JSON, one static page, served on your tailnet or your LAN: what waits on you (pull requests
to merge, questions to decide, places to step in), every project with its pipeline and bots,
every bot's rounds and cost, the machine and the guards. The look of the overview is a *set*:
`default` is the plain desk, `minimal` the three lists only (a phone, a panel), `fantasy` the
fleet as a game with a daily quest, mana, figures, levels and badges; [`docs/sets.md`](sets.md)
shows how to write one of your own. In `fleet.toml`:

    [page]
    set = "default"                   # what the page opens with; viewers can switch
    collect_every = "5m"
    [machines.box]
    page = { serve = "tailscale", path = "/fleet" }   # or caddy, nginx, none
    disks = ["/", "/data"]            # what the machine card shows
    gpu = false                       # true, or { lock = "/path" }, when nvidia-smi should be asked

Then, as root on the bots machine:

    fleet apply kit                   # this kit as a root-owned copy with /usr/local/bin/fleet
    fleet apply page fleet.toml --assets dashboard/assets --start

`apply page` installs the file as `/etc/fleet/fleet.toml`, the page under `<agents_dir>/fleet/`
(the guard's directory, where the JSON goes), your `--assets` next to it (optional:
`identities.json` with a name and a line per bot, `sprites/<bot>.png`, `sets/` of your own), and
`fleet-collect.service` and `.timer`, which run `fleet collect` as the guard every
`collect_every`, sandboxed; `--start` runs it once. It ends with the lines that put the directory
on the web for your `serve` (printed, not run: `tailscale serve` is yours). Everything under that
directory is served, the state files too; nothing there is secret, the JSON holds what GitHub
and the status files say.

Every command takes `/etc/fleet/fleet.toml` when it is given no file and the working directory
has none, so `fleet status` and `fleet doctor` work from anywhere on the machine after that.
`fleet collect` reads GitHub through the guard's App: install it read-only (Issues, Pull
requests, Checks) on every project repository; a project it cannot read shows an error instead
of data and an item to step in.

A shell instead of a browser:

    fleet status                      # the three lists, one line per project and bot, the machine
    fleet status myapp                # one project

Exit 2 says the JSON is older than 20 minutes: the timer is off or the collector fails;
`journalctl -u fleet-collect -n 20` says why.

## Every day

    fleet doctor all fleet.toml -v

One line per check: the repository reachable, labels and ruleset as the file says, each App
with its permissions and installed where it should be (your login sees that; a bot's does
not), every open `ready` set by someone trusted, the runner online. Exit 1 on a `fail`.
Then the machine half, for the host it runs on (or `--machine`) when that is a bots machine in
the file: each bot's account, its `.conf`, `claude` and the App's key in its home (root sees
them, a bot's run says `skip`), its timer, its status file, every inbox, the scripts and units.
Run it as root on the bots machine for the full picture; as your login it still gives the
GitHub half.

## Growing

A second project is `fleet add-project <name> --repo <owner>/<name> --stack <stack>`: it
appends the block, checks the file and prints the GitHub and machine steps for the new bots.
A bot alone is `fleet add-bot`. A second machine (haku's case: a laptop that sleeps, with a
guard and a courier that carries inbox mail to the workstation) is a `[machines.<name>]` table
with `courier = { to = ..., every = ..., ssh = ... }`; `fleet render` then gives `courier.sh` too.

## Order, from haku's experience

1. Week 1: labels, ruleset, CI in the project; the plan bot interactive; you set `ready`.
2. Week 2: the dev App and account, `bot-round` by hand, read the log, adjust prompt and
   allow list, only then the timer with N=1.
3. Week 3: `bot-review` as the plan App, by hand, then the timer. From here you only merge.
4. Then: house rules, the guard, the page (step 7); N to 2; a second project is an afternoon.

What tripped haku most often, so you do not repeat it: the fix round must hang on the
review's id, not on the head, or it stalls after its own push. GitHub fills `reviewDecision`
only when the ruleset requires a review; else read the reviews themselves. A bot without an
own account sees every key. And never build a stranger's `ready`; the timeline query above
is not optional.
