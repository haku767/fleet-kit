# fleet-kit

One `fleet.toml`, and a `fleet` command around it: set up and watch a fleet of Claude Code
bots that work on your GitHub projects, two bots per project (a plan bot that writes issues
and reviews, a dev bot that builds `ready` issues in headless rounds), each in its own Unix
account on a machine that is always on.

This is the tooling behind haku's fleet (haku767/fleet is its register and plans), pulled
out so that it pays for that fleet first and for the next person second. Status, 2026-10-30
(fleet PLANS 13, stage 3 complete): the file, `check`, `render`, `apply` (`conf`, `lists`,
`accounts`, `inbox`, `rounds`), `labels`, `ruleset`, `add-project`, `add-bot` and `doctor`
(GitHub and machine) work and run haku's fleet; the round scripts `bot-round`, `bot-review`
and `fleet-token` are the kit's own and `fleet apply rounds` installs them. What stays outside
is a machine's own (ssh keys, sudoers, deploy wrappers) and the page (haku's fleet repository).
[`docs/getting-started.md`](docs/getting-started.md) is the guide for a fleet of your own.

## The file

`fleet.toml` holds every fact about the fleet once: the owner, the machines, the stacks (test
command, allow list, environment), the projects with their bots, the guards, the
people who may set `ready`, and the agents: a person's own sessions that want an inbox of
their own (`[agents.<name>]` with `machine` and `account`; no rounds, no App, the courier
carries their mail like a bot's; an `account` equal to the agent's name is a service account of
its own, which `apply accounts` makes). Never a secret: App keys, runner tokens and the Claude logins
stay on the machine. [`examples/minimal.toml`](examples/minimal.toml) is the smallest fleet,
one machine, one project, two bots; [`examples/solo.toml`](examples/solo.toml) the small forms
below; haku's own file, two machines and seven projects, is in haku767/fleet.

A project has a **kind**: `session` (the owner's own session, no bots; an `[agents.<name>]`
gives it an inbox), `solo` (one dev bot in rounds) or `pair` (a plan bot too, for a project
with users and testers: it plans in sessions, writes issues, sets `ready`). Without `kind` the
bots present say which it is. One **reviewer** per fleet (`[fleet] reviewer = { name, account,
machine, uid }`) reviews every project's pull requests in rounds, one timer per project
(`bot-review-for@<project>`); a fleet without one keeps the plan bots' own review rounds. Two
**Apps** per fleet (`[apps] dev`, `review`; installed on all of the owner's repositories) serve
every bot, so a new project needs no App: dev bots write with the first, plan bots and the
reviewer comment and approve with the second (GitHub lets no author approve its own pull
request). A bot's own `app` still wins. With `[apps]` the machine runs the **token service**
`fleet-tokend` (account `fleet`, socket `/run/fleet/token.sock` for the `agents` group, the
Apps' keys under `/var/lib/fleet/apps/<slug>/`): it reads the caller's uid, looks the account
up in the file and mints a token for that project's repository and that role's rights only;
`fleet-token` asks it first and uses an account's own keys only where the service does not
serve it. No bot holds a key. A machine's **worker pool** (`workers = n` in `[machines.<m>]`:
the accounts `worker-1` to `worker-n`) has no project of its own: a worker gets the token of its
**assignment**, the file `/var/lib/fleet/assignments/<worker>.json` (worker, project, role
`dev`, `review`, `test` or `deploy`, the time), which only the service's account writes, and
nothing without one. A project of kind `pool` has no bot of its own: the **dispatcher**
(`fleet-dispatch`, a timer under the service's account) looks at such projects every five
minutes and gives a free worker a project and a role, `worker-round` in the worker's account
asks for it and runs that round once ([docs/pool.md](docs/pool.md)). `uid` on a bot, guard, agent or the reviewer pins its
Unix uid, and `machines/<m>/fleet.json` from `fleet render` hands a machine whose
configuration is code (`family = "nixos"`) its accounts, timers and lists as data.

## The command

| Command | State | What it does |
|---|---|---|
| `fleet check [fleet.toml]` | works | validates the file: every bot has a project and a stack, names and accounts unique, repositories well-formed, no secret in the file; exit 1 on an error |
| `fleet render [--out DIR] [--bot NAME] [fleet.toml]` | works | the derived files into `rendered/`: `bots/<account>.conf` per bot, named after the Unix account (what `bot-round` and `bot-review` source in place of their `case` blocks, the same variable names), `machines/<m>/lists.sh` (the install scripts' account lists), `machines/<m>/courier.sh`, `tables.json` (the page's tables), `rules-table.md` (the house rules' project table); `--bot` prints one `.conf`. An add-on stack (its `test` holds `{each}`) wraps the other stacks' commands and takes the project's `test_extra_<stack>` in place of `test_extra` when there is one |
| `fleet apply conf [--dir D] [--dry-run] [fleet.toml]` | works | writes the rendered `bots/<account>.conf` into `/etc/fleet/bots` (sudo; `--dir` for a trial), atomically, 0644, and removes a file there that the render no longer has and that carries the generated header; prints added, changed, removed |
| `fleet apply lists [--machine M] [--dir D] [--dry-run] [fleet.toml]` | works | writes this host's `machines/<host>/lists.sh` as `/etc/fleet/lists.sh` (a bots machine: the install scripts' account lists) and `courier.sh` as `/etc/fleet/courier.sh` (a machine with a courier), sudo, same rules as `apply conf`; the host is `uname -n` unless `--machine` says otherwise |
| `fleet labels <project>\|all [--apply] [-v] [fleet.toml]` | works | compares a project's repository with the fleet's labels (`[labels]` in the file, or the kit's defaults: `ready`, `needs-haku`, `next`, `live`, `size:S/M/L`, one `bot:<name>` per bot; `{owner}`, `{plan}`, `{dev}` in a description are filled in per project) and lists what to create or change; `--apply` writes it through `gh api` as whoever runs it (write access to the repository). Other labels are left alone, nothing is deleted |
| `fleet ruleset <project>\|all [--apply] [fleet.toml]` | works | a project with `reviews = N` wants the ruleset `main-rule` on its default branch: no deletion, no force push, a pull request with N approving reviews; the command shows the differences, `--apply` creates or updates it (admin rights: the owner, not a bot). Without `reviews` it only reports what the repository has |
| `fleet add-project <name> --repo O/R [--kind session\|solo\|pair] --stack S [--test CMD] [--ci ...] [--reviews N] [--plan NAME] [--dev NAME] [--no-plan] [--no-dev] [--machine M] [--paused] [fleet.toml]` | works | appends `[projects.<name>]` with its plan and dev bot (default `<name>-plan`, `<name>-dev`) before the guards, checks the result and writes only when it is clean; then prints what is still by hand: the Apps with their permissions and installation, labels, ruleset, the accounts and keys on the machine, the first round |
| `fleet add-bot <project> plan\|dev [--name N] [--account A] [--persona P] [--machine M] [fleet.toml]` | works | adds the one bot line to the project's block, same check and the same steps for that bot |
| `fleet doctor [project\|all] [-v] [--machine M] [fleet.toml]` | works | one line per check, `ok`/`warn`/`fail`/`skip`, exit 1 on a fail: the repository reachable, labels and ruleset as the file says, each bot's App with the permissions it needs (checks and actions read only where `ci` is not `no`), installed on the repository and its `reads` (seen only by the owner's login), every open `ready` set by someone trusted, the runner online, the guards' Apps. Then the machine half for this host (or `--machine`), when it is a bots machine in the file: each bot's account (home 750, linger, `~/agents`), its scratch directory, its `/etc/fleet/bots/<account>.conf` (root's, current), `claude` and the App's key in its home (root sees them, a bot gets `skip`), its timer on (off for a paused project), its status file fresh and signed in, every inbox in place and not stale, `/etc/fleet/lists.sh`, the scripts and units, the agents directory, the guard's report, the house rules. Without `gh` the GitHub half is skipped, the machine half still runs |
| `fleet apply rounds [--machine M] [--start] [--dir ROOT] [--dry-run] [fleet.toml]` | works | the headless rounds on a bots machine (arch family; sudo), with `[apps]` the token service too: installs the kit's `bot-round`, `bot-review` and `fleet-token` to `/usr/local/bin` and the four template units to `/etc/systemd/system`, root-owned, makes `agents_dir/status` and each bot's `work/` or `review/` and `log/`, `daemon-reload`, enables the timers of the machine's bots and disables a paused project's; starts nothing unless `--start` (the first round by hand first). NixOS: nothing, its module takes the rendered files |
| `fleet apply accounts [--machine M] [--dir ROOT] [--dry-run] [fleet.toml]` | works | the Unix side of a bots machine (arch family; sudo): the `agents` group and the agents directory (2775) with `inbox/` and `status/`; for every bot of the machine, every guard whose courier delivers here and every agent whose `account` is its own name an account (`useradd`, home 750 under `home_root`, in `agents`, linger on, `~/agents` → the agents directory), a dev bot's scratch directory under `scratch_root` and podman's `storage.conf` pointing there (never rewritten); the machine's `admin` (`[machines.<m>] admin = "<login>"`, optional) in `agents` and in every bot's group. ssh keys, sudoers and deploy wrappers stay with the machine's own script |
| `fleet apply inbox [--machine M] [--dir ROOT] [--dry-run] [fleet.toml]` | works | `agents_dir/inbox/<name>/` for every bot and guard of the fleet: owned by the recipient when it lives here, else by the courier guard that delivers for it; 1730 (the group drops, cannot list), `done/` (a courier's also `sent/`) 700; ACLs: the admin reads all, a default entry keeps the recipient's and the admin's rights on dropped notes; what is inside already is chowned to the recipient. A recipient without an account here is skipped |
| `fleet collect [--out F] [--machine M] [fleet.toml]` | works | the page's JSON, run on the bots machine as its guard (the timer comes with `apply page`): per project the open pull requests with review and checks and the issues the lists need, per bot its last round, today's cost and timer, the guards' reports, the machine (disks and gpu from `[machines.<m>]`), the 30-day history, the items that wait on the owner (merge, decide, step in) with when each was first seen; then `page` (set, sets, labels, personas) and `sets.<name>`, each set's own block from its collector half (`src/fleet_kit/sets/`; the kit's `fantasy` computes the quest, XP, levels and badges; an own set is `assets/sets/<name>.py` next to the page, [`docs/sets.md`](docs/sets.md)). `[page]` in the file chooses: `set`, `sets`, `collect_every`, `[page.labels]` (which label means decide and live), `[page.<set>]` a set's knobs |
| `fleet status [project] [--json F] [fleet.toml]` | works | the collector's JSON as text: what waits on the owner (merge, decide, step in), one line per project (ready issues, open pull requests, the next issue, paused) and per bot (state, today's runs and cost, timer), the machine and the guards; `--json` names the file, else `<agents_dir>/fleet/fleet.json` from the fleet file; exit 2 when the JSON is older than 20 minutes, 1 when it is missing |
| `fleet apply kit [--dir ROOT] [--dry-run]` | works | this kit as a root-owned copy under `/usr/local/lib/fleet/kit` (the package's `.py` files and `data/`, byte-compiled; a `SOURCE` note with path and commit) and the launcher `/usr/local/bin/fleet` (`python3 -I` with that copy on its path), so a system unit runs `fleet` without anybody's clone, pip or a virtualenv; sudo. Updating is running the new clone's kit once more: `sudo env PYTHONPATH=<clone>/src python3 -m fleet_kit apply kit` |
| `fleet apply page [--machine M] [--assets DIR] [--start] [--dir ROOT] [--dry-run] [fleet.toml]` | works | the page's collector on a bots machine (arch family; sudo): the file as `/etc/fleet/fleet.toml` (the unit reads it there), `agents_dir/fleet/` and `state/` (2755, the guard's), the kit's page files (`data/page`: `index.html`, `sets/*.js`; root-owned) and `--assets DIR` mirrored into `assets/` (identities, sprites, own sets; root-owned, a file gone from DIR goes), `fleet-collect.service` and `.timer` from the kit's data with the guard, its home, `agents_dir` and `[page] collect_every` filled in (today's sandbox; a machine without `gpu` also loses devices and other processes), `daemon-reload`, the timer on; `--start` runs the collector once now. Refuses until `apply kit` put this very kit there. Then prints the serve lines for `[machines.<m>] page = { serve = "tailscale" \| "caddy" \| "nginx" \| "none", path = "/fleet" }` (never run: the proxy is the owner's; for tailscale the `off` lines for older entries under the path too). NixOS: nothing |

Every command takes `fleet.toml` in the working directory, else `/etc/fleet/fleet.toml` (what `apply page` installs), when no file is named.

Python 3.11 or newer, standard library only. To try it without installing:

    PYTHONPATH=src python3 -m fleet_kit check examples/minimal.toml

or `pip install -e .` for the `fleet` command. Tests: `python3 -m unittest discover tests`; `sh tests/check.sh` runs them and shellcheck over the installed shell scripts, which is what the CI runs on every pull request (`docs/ci-workflow.yml`, copied by hand to `.github/workflows/ci.yml`).

## Layout

- `src/fleet_kit/model.py`: loads the file, the checks.
- `src/fleet_kit/edit.py`: `add-project` and `add-bot` (text insertion, the file keeps its comments; the GitHub steps).
- `src/fleet_kit/doctor.py`: the GitHub checks, one Finding each; a fake `gh` in the tests.
- `src/fleet_kit/machine.py`: the machine checks, the same Finding; a temporary root, a fake `systemctl` and fake owners in the tests, so they run without root.
- `src/fleet_kit/accounts.py`: `fleet apply accounts` and `fleet apply inbox`; every system command goes through one function, which the tests record.
- `src/fleet_kit/rounds.py`: `fleet apply rounds`; `src/fleet_kit/data/`: `bot-round`, `bot-review`, `fleet-token`, the token service `fleet-tokend` with its unit, and the template units the kit ships (the four per-bot ones and `bot-review-for@` for the reviewer), for a worker pool the dispatcher `fleet-dispatch` and `worker-round` with their units (MIT; from haku's dotfiles, where they ran since 2026-10-07). What is a fleet's own in them comes from the `.conf`: `owner`, `guard`, `agents_dir`, the `[defaults.round]`/`[defaults.review]` knobs; a `.conf` without those lines runs with the values haku's fleet had.
- `src/fleet_kit/data/fleet-box`: the container a bot builds and tests in ([docs/box.md](docs/box.md)): the clone writable, nothing else of the account, the account's own network; not installed by `apply rounds` yet and not yet used by the rounds.
- `src/fleet_kit/labels.py`, `ruleset.py`: what a repository should have, the comparison, the writes; `github.py` runs `gh api`.
- `src/fleet_kit/page.py`: `fleet apply kit` and `fleet apply page`; `data/fleet-collect.service` and `.timer` are the unit templates; a trial root and a fake `systemctl` in the tests.
- `src/fleet_kit/collect.py`: `fleet collect`, one class with one `run` function for every command (the tests hand in a fake); `src/fleet_kit/sets/`: the sets' collector halves, the interface in its docstring, `fantasy.py` the kit's.
- `src/fleet_kit/data/page/`: the page. `index.html` is the frame (the JSON every minute, the side menu, the four views by hash, dark and light, the helpers); `sets/<name>.js` a look of the overview with its own logic, the kit's `default` (the plain desk), `minimal` (the three lists only) and `fantasy` (quest, mana, figures, XP, badges, drawn from its collector half's block). A set calls `fleet.set(name, {overview, project?, bot?, machine?, css?, after?, pinned?})` with the frame's helpers; an own set is `assets/sets/<name>.js` next to the page, picked by `[page] set` or the line under every view. To try it: a directory with the page, `sets/`, a `fleet.json` and optionally `assets/` (identities, sprites), `python3 -m http.server`.
- `src/fleet_kit/status.py`: `fleet status`, the JSON's lists as text.
- `src/fleet_kit/render.py`: what the tool derives (its docstring lists the files).
- `src/fleet_kit/cli.py`: the command.
- `examples/minimal.toml`: the smallest fleet.
- `tests/`: unittest, no fixtures beyond the example.

Maintained by the two guards of haku's fleet through pull requests;
haku merges. MIT, see `LICENSE`.
