#!/usr/bin/env bash
# Stops (exit 1) when a release's commit is not on main: only reviewed code is published.
#   bash scripts/tag-on-main.sh [COMMIT [MAIN_REF]]     defaults: HEAD, origin/main
# The caller fetches main first (the repo is public, so no credentials). Exit 2: a ref is unknown.
set -uo pipefail
commit="${1:-HEAD}"
main="${2:-origin/main}"
git rev-parse --verify --quiet "$commit^{commit}" >/dev/null || { echo "::error::unknown commit $commit" >&2; exit 2; }
git rev-parse --verify --quiet "$main^{commit}" >/dev/null || { echo "::error::unknown ref $main" >&2; exit 2; }
git merge-base --is-ancestor "$commit" "$main" && exit 0
echo "::error::the release's commit is not on main; publish only from a commit that is on main" >&2
exit 1
