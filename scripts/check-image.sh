#!/usr/bin/env bash
# What must not be in an image, checked before it is published (see docs/developer/releasing on omnikrux.com):
#   bash scripts/check-image.sh IMAGE...
# Per image: forbidden files in any layer, secrets and home paths, uid 10001 (scripts/check_image.py),
# then Trivy's secret scan and its high and critical vulnerabilities (.trivyignore.yaml applies).
# Exit 0: clean. 1: findings (the file or variable is named, never its content). 2: a check could not run.
set -uo pipefail

[ $# -gt 0 ] || { echo "usage: check-image.sh IMAGE..." >&2; exit 2; }
cd "$(dirname "$0")/.." || exit 2
. scripts/lib-trivy.sh
py=""
for c in python3 python; do "$c" -c "" 2>/dev/null && py="$c" && break; done
[ -n "$py" ] || { echo "ERROR no python" >&2; exit 2; }
work="$(mktemp -d)" || exit 2
trap 'rm -rf "$work"' EXIT
trap 'exit 2' INT TERM
cp .trivyignore.yaml "$work/" || exit 2
# Git Bash: give Docker a Windows path.
host_work="$(cd "$work" && (pwd -W 2>/dev/null || pwd))"

status=0
worse() { [ "$1" -le "$status" ] || status="$1"; }  # the worst code of any check wins
for image in "$@"; do
  echo "check $image"
  if ! docker save -o "$work/image.tar" "$image"; then
    echo "ERROR could not save $image" >&2
    worse 2
    continue
  fi
  "$py" -I scripts/check_image.py "$work/image.tar"
  code=$?
  [ "$code" -le 1 ] || code=2
  worse "$code"
  # Secrets of any rating, vulnerabilities only high and critical.
  trivy_scan "$host_work" --scanners secret --exit-code 3 >"$work/trivy.txt" 2>&1
  code=$?
  [ "$code" -ne 0 ] || { trivy_scan "$host_work" --scanners vuln --severity HIGH,CRITICAL --exit-code 3 >"$work/trivy.txt" 2>&1; code=$?; }
  [ "$code" -eq 0 ] || tail -n 60 "$work/trivy.txt"
  case "$code" in 0) ;; 3) echo "FINDING trivy: see above"; worse 1 ;; *) echo "ERROR trivy could not run" >&2; worse 2 ;; esac
  rm -f "$work/image.tar"
done
exit "$status"
