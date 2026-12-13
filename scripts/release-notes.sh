#!/usr/bin/env bash
# Draft release notes for a tag, to edit before publishing:
#   bash scripts/release-notes.sh kubernetes-v0.1.0-alpha.2 > notes.md
# The commit list starts at the same app's previous tag. The tag must exist.
set -euo pipefail

tag="${1:?usage: release-notes.sh <app>-v<version>}"
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { echo "no tag $tag" >&2; exit 1; }
prev="$(git describe --tags --abbrev=0 --match "${tag%-v*}-v*" "$tag^" 2>/dev/null || true)"

cat <<EOF
# $tag

## Changes${prev:+ since $prev}

EOF
git log --no-merges --pretty='- %s' "${prev:+$prev..}$tag"
cat <<EOF

## Security

- Security fixes in this release: none / list them.
- Scan (scripts/scan.sh) on the release commit: clean / list accepted findings and why.
- The SBOM of each image is attached (CycloneDX).

## Upgrading

- Back up the data volumes first.
- Steps beyond replacing the image: none / list them.
EOF
