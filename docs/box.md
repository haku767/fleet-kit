# The box: where a bot builds and tests

A bot that builds a pull request runs code it did not write: the project's, and the build
scripts of every dependency the project pulls in. In its own account that code can read what
the account can read: the session's credentials in `~/.claude`, the token cache, the token
service's socket. `fleet-box` (`src/fleet_kit/data/fleet-box`) runs one command in a rootless
podman container of the calling account that has the clone and nothing else of it:

    cd ~/work/17
    fleet-box --dev-shell --cache /data/bot/cargo -e CARGO_HOME=/data/bot/cargo -- cargo test --workspace

The bot's session stays outside. It clones before, runs the checks through the box, and
commits, pushes and comments after, with its token, which the box never saw.

## What the command has

| | |
|---|---|
| writable | the clone at its own path (the git work tree around the current directory, or `--clone`), each `--cache DIR`, `/tmp` and `$HOME` (`/home/box`, both tmpfs, gone with the container) |
| read-only | the root, `/nix/store`, each `--ro DIR`, a linked work tree's repository (`.git` of the clone it was added from) |
| not there | the account's home, `/run` of the host (the token service's socket), the caller's environment except the proxy variables and what `-e` names |
| network | the account's own: rootless podman's `pasta` sends every packet as the account's uid, so the machine's egress rules apply unchanged. Of the host's `127.0.0.1` only the proxy's port (from `$https_proxy`, when the proxy is local) and each `--port N` are reachable |
| card | none; with `--gpu` the graphics card through CDI (`nvidia.com/gpu=all`) |
| rights | no capabilities, no new privileges, the account's uid (`--userns=keep-id`), so files in the clone keep their owner |

The clone is never the account's home or a directory that holds it; `fleet-box` refuses that.

## Where the tools come from

**The tools tree** (the default). The root is a directory of links into `/nix/store`; no image
is built, pulled or stored. The machine provides the tree and names it in `FLEET_BOX_TOOLS`
(default `/etc/fleet/box-tools`): `bin/` becomes `/bin`, every entry of `etc/` that entry of
`/etc`, every entry of `share/` that entry of `/usr/share`. On NixOS it is one derivation:

    environment.etc."fleet/box-tools".source = pkgs.runCommand "fleet-box-tools" { } ''
      mkdir -p $out/etc/ssl $out/share
      ln -s ${pkgs.buildEnv { name = "fleet-box-bin"; pathsToLink = [ "/bin" ];
              paths = with pkgs; [ bashInteractive coreutils gnugrep gnused gawk findutils diffutils
                                   gnutar gzip xz which procps util-linux git curl python3 ]; }}/bin $out/bin
      ln -s ${pkgs.cacert}/etc/ssl/certs $out/etc/ssl/certs
      ln -s ${config.environment.etc.fonts.source} $out/etc/fonts
      ln -s ${pkgs.tzdata}/share/zoneinfo $out/etc/zoneinfo
      ln -s ${pkgs.tzdata}/share/zoneinfo $out/share/zoneinfo
    '';

**The project's dev shell** (`--dev-shell`). `nix print-dev-env` runs outside the box: it
evaluates the clone's flake and fetches or builds the shell's packages in the nix sandbox; no
hook of the project runs there. The result is a file under `~/.cache/fleet-box/env/`, kept
until `flake.nix` or `flake.lock` change, with a profile beside it that holds the store paths
against the garbage collector. Inside, the file is sourced before the command; the shell hook
runs there. `--env-file FILE` sources a file of your own instead.

**An image** (`--image NAME`), for a project whose toolchain is an image (a CUDA stack). The
image is the root, read-only like the tree; `/nix/store` is not mounted.

## What the box shows

A check that passes in the account and fails in the box names something the project takes
from the host without saying so. Seen on the first project that went through: a UI test
suite that laid out text with the host's fonts, a test that called `pkill`, one that needed
`python3`, one that needed the time zone database. Each of them is either the project's (its
dev shell names it) or every project's (the tools tree carries it); the list above is the
second kind.

## What it does not do

- It does not limit memory, CPU or the size of the caches: a rootless container without a
  user session has no cgroup of its own to limit. `--timeout SECS` ends a run.
- It does not narrow the account's network: what the account may reach, the command may
  reach, apart from the host's loopback. A machine that lets the account onto a private
  network lets the box onto it.
- It does not decide what runs in it. The round's allow list does, see below.

## In the rounds

A project's rounds use the box when one of its stacks is a box stack: an add-on (its `test`
wraps the others' commands with `{each}`) with `box = true`.

    [stacks.box]
    test = "bot-round box {each}"
    box = true
    intro = "in the build container, one per call"
    allow = ["bot-round box *", "nix flake lock*"]
    env = { CARGO_HOME = "{scratch}/cargo" }      # the container has no ~/.cargo

    [projects.app]
    stacks = ["rust", "box"]

What changes for that project's dev bot:

- **The checks** in its prompt are the box stack's wording: `bot-round box cargo test`, one per
  call. `test_extra_<stack>` gives the project's extra check in the same form.
- **The allow list** is the box stack's alone (beside `git`, `gh` and the reading commands every
  round has): the other stacks' commands and the project's `allow_extra` are left out, so
  nothing that builds or tests is allowed in the account itself.
- **`bot-round box <command...>`** runs the command through `fleet-box` with the options from
  the bot's `.conf` (root's, like the allow list): the bot's scratch directory as the cache, the
  round's environment by name, `--dev-shell` when the work tree has a `flake.nix`. It refuses to
  run outside a work tree under the bot's `work/`. The caller chooses the command, never the
  mounts.

The account needs sub-uids for rootless podman, and `fleet-box` and its tools tree on the
machine. git and gh stay outside the box: it has no credentials.
