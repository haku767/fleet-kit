#!/bin/sh
# What a change has to pass, in one place: the tests and shellcheck over the shell scripts the
# kit installs. The CI workflow runs exactly this, so does anyone before a pull request:
#
#     sh tests/check.sh
#
# Of shellcheck's levels, errors count: a script the shell may not run as written. Its
# warnings and notes are printed as a count, not as a failure. Without shellcheck on the PATH
# the step is named as skipped, and CHECK_STRICT=1 (the CI) makes that a failure, so that a
# missing tool does not read as a clean run.
set -eu
cd "$(dirname "$0")/.."

echo "== tests (python $(python3 -c 'import platform; print(platform.python_version())'))"
PYTHONPATH=src python3 -m unittest discover tests

# the workflow that runs is a copy of docs/ci-workflow.yml (why: at that file's top)
if [ -f .github/workflows/ci.yml ]; then
  echo "== .github/workflows/ci.yml against docs/ci-workflow.yml"
  cmp .github/workflows/ci.yml docs/ci-workflow.yml
fi

# every file under data/ that starts with a shell's shebang
scripts=""
for f in src/fleet_kit/data/*; do
  [ -f "$f" ] || continue
  case "$(head -n 1 "$f")" in
    '#!/bin/sh'*|'#!/usr/bin/env sh'*|'#!/bin/bash'*|'#!/usr/bin/env bash'*) scripts="$scripts $f" ;;
  esac
done
scripts="$scripts tests/check.sh"

echo "== shellcheck:$scripts"
if ! command -v shellcheck >/dev/null 2>&1; then
  if [ "${CHECK_STRICT:-0}" = 1 ]; then
    echo "shellcheck is not on the PATH" >&2
    exit 1
  fi
  echo "skipped: shellcheck is not on the PATH"
  exit 0
fi
# the list is split on purpose (the names have no spaces), hence SC2086 off twice
# shellcheck disable=SC2086
shellcheck --severity=error $scripts
# shellcheck disable=SC2086
below=$(shellcheck --format=gcc $scripts 2>/dev/null | wc -l) || true
echo "no errors; $below warning(s) and note(s) below that level"
