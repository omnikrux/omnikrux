#!/usr/bin/env bash
# Stops (exit 1) when an image version is already in the registry: a version is never replaced.
#   bash scripts/image-new.sh ghcr.io/omnikrux/omnikrux-hub:0.1.0   (needs docker login)
# Exit 0: the tag does not exist. 1: it exists. 2: the registry's answer is not understood.
set -uo pipefail
ref="${1:?usage: image-new.sh IMAGE:TAG}"
if out="$(docker buildx imagetools inspect "$ref" 2>&1)"; then
  echo "::error::$ref already exists; a version is never replaced"
  exit 1
fi
echo "$out" | grep -qiE 'not found|manifest unknown|name unknown' && exit 0
echo "$out"
exit 2
