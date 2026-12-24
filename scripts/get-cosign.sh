#!/usr/bin/env bash
# get-cosign.sh DIR [DOCKERFILE]: downloads cosign into DIR, at the version and sha256 the Dockerfile pins
# (one place to change), and makes it executable only after the checksum matches.
# COSIGN_BASE_URL replaces the release address (the tests point it at a local file).
set -euo pipefail
dir="${1:?usage: get-cosign.sh DIR [DOCKERFILE]}"
dockerfile="${2:-$(dirname "$0")/../Dockerfile}"
case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64 | arm64) arch=arm64 ;;
  *) echo "::error::no cosign for $(uname -m)" >&2; exit 2 ;;
esac
pin() { sed -n "s/^ARG $1=\\([^ ]*\\)\$/\\1/p" "$dockerfile" | head -n 1; }
version="$(pin COSIGN_VERSION)"
sha="$(pin "COSIGN_$(echo "$arch" | tr a-z A-Z)_SHA256")"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$sha" =~ ^[0-9a-f]{64}$ ]] || {
  echo "::error::no cosign version or checksum in $dockerfile" >&2; exit 2; }
base="${COSIGN_BASE_URL:-https://github.com/sigstore/cosign/releases/download/v$version}"
mkdir -p "$dir"
curl -fsSL --retry 3 -o "$dir/cosign" "$base/cosign-linux-$arch"
if ! (cd "$dir" && printf '%s  cosign\n' "$sha" | sha256sum --strict -c -); then
  rm -f "$dir/cosign"
  echo "::error::cosign does not match its checksum" >&2
  exit 1
fi
chmod 755 "$dir/cosign"
