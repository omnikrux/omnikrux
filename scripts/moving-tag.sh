#!/usr/bin/env bash
# Says whether the moving tag (latest or alpha) may move to a version: it moves only when the version
# is the highest of its kind already published. Stable versions compete with stable ones, and
# pre-releases with pre-releases, so a patch for an older version leaves the tag alone.
#   bash scripts/moving-tag.sh VERSION < list-of-existing-tags     prints "move" or "keep"
# Tags that are not versions (-amd64, moving tags, digests) are ignored. Needs GNU sort -V.
set -euo pipefail
version="${1:?usage: moving-tag.sh VERSION < tags}"
stable='^[0-9]+\.[0-9]+\.[0-9]+$'
pre='^[0-9]+\.[0-9]+\.[0-9]+-(alpha|beta|rc)\.[0-9]+$'
kind="$stable"; [[ "$version" =~ $stable ]] || kind="$pre"
[[ "$version" =~ $kind ]] || { echo "not a version: $version" >&2; exit 1; }
highest="$( { grep -E "$kind" || true; echo "$version"; } | sort -V | tail -n 1)"
[ "$highest" = "$version" ] && echo move || echo keep
