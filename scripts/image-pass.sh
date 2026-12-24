#!/usr/bin/env bash
# Hands a checked image from one job to the next, and proves the next job got the same image.
#   bash scripts/image-pass.sh save IMAGE DIR    writes DIR/image.tar.gz and DIR/image-id.txt
#   bash scripts/image-pass.sh load IMAGE DIR    loads DIR/image.tar.gz as IMAGE; exit 1 when its
#                                                ID is not the one in DIR/image-id.txt
# Exit 2: a bad call or a docker error.
set -euo pipefail
mode="${1:-}" image="${2:-}" dir="${3:-}"
[ -n "$image" ] && [ -n "$dir" ] || { echo "usage: image-pass.sh save|load IMAGE DIR" >&2; exit 2; }
id() { docker image inspect --format '{{.Id}}' "$image"; }
case "$mode" in
  save)
    mkdir -p "$dir"
    id > "$dir/image-id.txt"
    docker save "$image" | gzip -1 > "$dir/image.tar.gz"
    ;;
  load)
    gunzip -c "$dir/image.tar.gz" | docker load >/dev/null
    want="$(cat "$dir/image-id.txt")"
    got="$(id)"
    [ "$want" = "$got" ] || { echo "::error::$image is not the image that was checked ($got, not $want)" >&2; exit 1; }
    ;;
  *) echo "usage: image-pass.sh save|load IMAGE DIR" >&2; exit 2 ;;
esac
