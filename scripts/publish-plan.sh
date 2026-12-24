#!/usr/bin/env bash
# Which images a release tag publishes (used by .github/workflows/publish.yml):
#   bash scripts/publish-plan.sh kubernetes-v0.1.0-alpha.2
# Prints version=, moving= (alpha for a prerelease, latest for a release) and targets= (a JSON list
# of Dockerfile targets). Anything else: a message on stderr and exit 1.
set -euo pipefail

tag="${1:-}"
re='^([a-z]+)-v([0-9]+\.[0-9]+\.[0-9]+(-(alpha|beta|rc)\.[0-9]+)?)$'
[[ "$tag" != *$'\n'* && "$tag" =~ $re ]] || { echo "not <app>-v<number>.<number>.<number>[-alpha|-beta|-rc.<n>]: a tag" >&2; exit 1; }
app="${BASH_REMATCH[1]}"
version="${BASH_REMATCH[2]}"
case "$app" in
  kubernetes|monitoring|email|calendar|compliance|assistant|hub) targets="[\"$app\"]" ;;
  cloud) targets='["infra"]' ;;
  security) targets='["secops"]' ;;
  agents) targets='["agents","agents-shell"]' ;;
  *) echo "no image for the app in this tag" >&2; exit 1 ;;
esac
echo "version=$version"
echo "moving=$([[ "$version" == *-* ]] && echo alpha || echo latest)"
echo "targets=$targets"
