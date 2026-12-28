# The worker pool

A fleet can give every project a dev bot of its own (`kind = "solo"`, `"pair"`), or keep a
**pool**: a number of accounts per machine that belong to no project, and a dispatcher that
gives a free one the work that is there. A project in the pool costs no account, no timer and
nothing at all while it has no work. [examples/pool.toml](../examples/pool.toml) is such a fleet.

## In the file

```toml
[machines.box]
role = "bots"
workers = 2            # the accounts worker-1 and worker-2
worker_uid = 1210      # optional: worker-1's uid, worker-2 gets the next one

[projects.myapp]
repo = "example/myapp"
kind = "pool"          # no dev table: the pool builds and reviews it
stacks = ["python-uv"]

[defaults.dispatch]    # optional, these are the defaults
every = "5m"           # the dispatcher's look, and how often a worker asks for work
stale = "3h"           # an assignment nobody finished is taken back after this
```

`fleet check` wants `[apps] dev` and `review` for a pool project (a worker's token comes from
the token service, there is no key in its account) and a machine with `workers`. The fleet's
reviewer, if the file names one, keeps reviewing the projects that have a dev bot; a pool
project is reviewed by the pool. Both forms can stand in one file, so a fleet moves a project
at a time: drop its `dev` table, write `kind = "pool"`.

Only the owner (and `ready_also`, and a plan bot as below) may set `ready` in a pool project. The review App is not
trusted there, also in a fleet with a reviewer: a worker in the role review holds it.

A pool project may keep a **plan bot**: an account that plans in sessions with the owner, writes
the issues and sets `ready`; it has no rounds, the pool reviews. It needs an App of its own,
named in its table, because a worker in the role review holds the fleet's review App and who
builds must not be able to hand out work:

```toml
[projects.myapp]
kind = "pool"
plan = { name = "myapp-plan", app = "example-fleet-plan" }
```

Make that App like the review App (Contents read; Issues and Pull requests read/write), install
it on the project's repository only, and put its key beside the others. The token service gives
the plan bot that App's token for its repository; `ready` from it is trusted in this project.

## Who does what

| Part | Account | What it does |
|---|---|---|
| `fleet-dispatch` (`fleet-dispatch.timer`) | the token service's (`fleet`) | reads GitHub with a read-only token, writes `/var/lib/fleet/assignments/<worker>.json`, takes it back when the round has ended. Writes nothing on GitHub, calls no model. |
| `fleet-tokend` | the same | gives a worker the token of its assignment (role `dev`: the dev App, write, that repository; `review`: the review App) and tells it the assignment; nothing without one. |
| `worker-round` (`worker-round@<worker>.timer`) | the worker | asks for the assignment; none: ends at once. One: `bot-round --project <p>` or `bot-review --project <p>`, once, then says in `<agents_dir>/status/<worker>-worker.json` that the round has ended. |

`fleet render` writes for every worker and every pool project two files,
`bots/<worker>.<project>.dev.conf` and `.review.conf` (what `bot-round` and `bot-review` read,
root's like every conf), and `machines/<m>/fleet.json` carries `pool` (workers, projects, the
dispatcher's account, period and paths), the workers under `accounts` (kind `worker`) and their
timers. On a machine of the arch family `fleet apply accounts`, `inbox`, `conf` and `rounds`
make the accounts, inboxes, confs, scripts and units as for the other bots; a worker needs
Claude Code signed in, like a dev bot.

A worker's home holds one clone per project it has had (`~/<repository>`), its worktrees under
`~/work/<project>/`, its review checkouts under `~/review/<project>/`; its build caches are per
project under `<scratch_root>/<worker>/<project>/`. Nothing is shared between workers.

## What counts as work

- **review**: a pull request of the dev App that closes an issue, no draft, checks not running,
  without an approval or a change request of the review App on its head.
- **dev**: an open `ready` issue without `live` or `needs-haku` that no open pull request
  closes; or a pull request of the dev App whose checks fail, whose latest review on the
  head asks for changes, or that has a merge conflict with the main branch (approved or not:
  the fix round merges the main branch into the branch, never rebases, and the new head is
  reviewed again; while GitHub has not computed whether it merges, it is no work).

Review is one worker per project. Dev work is handed out **per item**: one `ready` issue to
build or one pull request to fix, as many at once as there are free workers, so several workers
build in one project at the same time. The assignment names the item,

    {"worker": "worker-2", "project": "myapp", "role": "dev", "since": "…", "item": ["build", 12], "key": "12"}

the token service passes it on (`fleet-token assignment` prints `myapp dev <since> build 12`),
and `worker-round` starts `bot-round --project myapp --only build 12` (or `--only fix <pull
request>`): a round that does exactly that or ends `idle`. An issue is never two workers' at
once: a fix belongs to the issue its pull request closes (`key`), and waits while that issue is
still held.

The order: review before dev. Among dev items the projects take turns (every project's first
item, then every project's second; what a project holds already counts), the project served
longest ago first; within a project fixes before builds, `next` first among the builds, then
the lowest number. The worker that had an issue last gets its next item when it is free (its
worktree is there), otherwise any free worker takes it and adopts the pull request; a review
goes to another worker than the one that built last, when one is free. There is no limit per
project: the pool's size is the limit. Whoever sets `ready` on several issues at once chooses
issues that do not touch the same files; a conflict that happens anyway is fix work.

**An assignment is one round.** When it has ended the dispatcher takes the file back at its
next look and hands out what is there then, to whoever is free. Work whose round changed
nothing (it ended `idle`: no issue a trusted actor set `ready`, every slot busy, the head was
looked at already) is not handed out again until GitHub shows something new; a round that
could not work (`offline`, `not-signed-in`, `no-claude`, a first attempt without a pull request) is.
An issue a round marked for the owner (`needs-haku`) is no work while it carries the mark. When
a trusted actor takes the mark off and `ready` stays, it is work again and the worker that
stopped there goes on in its worktree and branch; nobody has to call `bot-round retry` in a
worker's account.
The dispatcher does not decide what a round may do: who set `ready`, how many reviews a pull
request gets and when the owner is called stay with `bot-round` and `bot-review`.

## Looking at it

    fleet-dispatch --dry-run           # what a look would do (as any account the token service serves with read rights)
    cat <agents_dir>/status/dispatch.json   # the last look: who has what, what waits, notes
    worker-round status                # in a worker's account: its assignment, the last one it worked on
    journalctl -u fleet-dispatch       # one line per assignment handed out or taken back

## Limits today

- The roles `test` and `deploy` exist in the token service; the dispatcher hands out `dev` and
  `review` only, and `worker-round` has no round for the other two.
- A round's state (attempts per issue, reviews per pull request) is the worker's own. The
  dispatcher keeps an issue with the worker that had it; when another worker takes over, it
  adopts the pull request from GitHub and starts its own count.
- The page's JSON carries the pool, the page itself does not draw it yet: `fleet.json` has
  `pool` on a machine with workers, `{at, projects, workers, waiting, notes, timer}` (`projects`: the pool's here, by the names
  the page's `projects` have). A worker there is
  `{name, state, assignment, round, cost_today, rounds_today}`: `assignment` is what the
  dispatcher's last look gave it (`project`, `role`, `since`, for dev the `item`), `round` the
  last round the worker ran or runs (`project`, `role`, `started`, `ended`, `outcome`, and from
  the round's own status `what`, `cost_usd`, `turns`, `signed_in`), `state` is `free`,
  `assigned` (the worker has not asked yet), `working` or `ended` (the dispatcher has not
  looked since). A round writes `what` as soon as it knows its item ("#12 attempt 1",
  "PR 13 review 1"), so a view can say who builds which issue and who reviews which pull
  request while it happens.
