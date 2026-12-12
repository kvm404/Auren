#!/usr/bin/env bash
# Which of the slower CI jobs (.github/workflows/test.yml) a pull request needs, from the files it changes.
# The changed file names come in on stdin, NUL-separated (git diff -z: a name may hold any other character);
# for each job this prints NAME=true or NAME=false, for $GITHUB_OUTPUT. Every job is true when the workflow,
# this script or a root .gitattributes/.gitignore changes (they change what git checks out and archives). The
# test job isn't here: it always runs. The workflow runs every job on a push to main and when this exits
# non-zero.
#
# A job that checks one part of the repository is true when that part changes (android, mascot, brew).
# A job that checks the whole program is true unless every change is in a place it can't see (macos, arch):
# a file in a new folder makes it run, never skip.
set -euo pipefail

all=false
list="$(mktemp)"
trap 'rm -f "$list"' EXIT
cat >"$list"

# grep's status is 0 for a match, 1 for none, and anything else is an error, which stops the script
grepq() { local rc=0; grep -Eqz "$@" "$list" || rc=$?; ((rc <= 1)) || exit "$rc"; return "$rc"; }
changed() { grepq -e "$1"; }            # a changed file matches
outside() { grepq -v -e "$1"; }         # a changed file matches none of these

changed '^(\.github/(workflows/test\.yml|ci-paths\.sh)|\.gitattributes|\.gitignore)$' && all=true

out() {   # out NAME TEST PATTERN
  if [[ $all == true ]] || "$2" "$3"; then echo "$1=true"; else echo "$1=false"; fi
}

# The phone app: android/ (its version comes from pyproject.toml), and any Gradle wrapper jar in the repository
# (the wrapper validation checks them all)
out android changed '^(android/|pyproject\.toml$)|(^|/)gradle-wrapper\.(jar|properties)$'
# The mascot's QML tests
out mascot changed '^(mascot/|tests/mascot/|tests/test_mascot_bubble\.py$)'
# The Homebrew formula's rename test: the formula, and the installer it checks for
out brew changed '^(packaging/homebrew/|tests/brew_rename\.sh$|install-macos\.sh$)'
# The Mac checks: the program, the mascot and the Homebrew formula, not the Linux packaging, the phone app or
# the docs (README.md and LICENSE stay: the formula's test and the package metadata read them)
out macos outside '^((android|docs|experiments|omarchy-plugin|systemd|packaging/arch|\.github)/|install\.sh$|(CHANGELOG|CONTRIBUTING)\.md$)'
# The Arch package: what it installs, not the tests, the phone app, the Mac files or the docs
out arch outside '^((android|docs|experiments|tests|packaging/homebrew|\.github)/|install-macos\.sh$|(CHANGELOG|CONTRIBUTING)\.md$)'
