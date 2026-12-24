#!/usr/bin/env bash
# Vulnerability scan and SBOMs, run by hand (see docs/developer/releasing on omnikrux.com):
#   bash scripts/scan.sh                 pip-audit, npm audit, then builds every image and scans it
#   bash scripts/scan.sh IMAGE...        the same, but scans these images (a release's own tags)
# Everything goes to scan-out/ (git-ignored): one log per check and a CycloneDX SBOM per image.
# Exit 0: clean. 1: findings (pip-audit: any; npm audit and Trivy: high or critical). 2: a check
# could not run. Needs Docker, Node and uv. The Trivy database is kept in one Docker volume.
set -uo pipefail

# Pinned, each at least two weeks old when chosen.
TRIVY=aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb
PIP_AUDIT=pip-audit@2.10.1
CACHE=omnikrux-scan-cache

cd "$(dirname "$0")/.." || exit 2
out=scan-out
rm -rf "$out" && mkdir -p "$out" || exit 2
# Findings with no release to move to yet, each with a reason and an expiry date.
cp .trivyignore.yaml "$out/" || exit 2
# Git Bash: give Docker a Windows path and keep it from rewriting container paths.
host_out="$(cd "$out" && (pwd -W 2>/dev/null || pwd))"
uv() { python -m uv "$@"; }

built=()
cleanup() {
  # docker save leaves a .docker_temp file when it is stopped halfway.
  rm -f "$out/image.tar" "$out"/.docker_temp_*
  [ ${#built[@]} -eq 0 ] || docker rmi "${built[@]}" >/dev/null
}
trap cleanup EXIT
trap 'exit 2' INT TERM

status=0
summary=()
# result NAME CODE [FINDINGS_CODE]: 0 is clean, FINDINGS_CODE (default 1) means findings.
result() {
  if [ "$2" -eq 0 ]; then
    summary+=("ok        $1")
  elif [ "$2" -eq "${3:-1}" ]; then
    summary+=("FINDINGS  $1")
    [ "$status" -eq 2 ] || status=1
  else
    summary+=("ERROR     $1")
    status=2
  fi
}

echo "pip-audit (backend/uv.lock)"
if (cd backend && uv export --frozen --all-groups --no-emit-project -q -o "../$out/requirements.txt"); then
  # Without this pip-audit skips the Linux-only packages (they ship in the images) on Windows.
  sed -i 's/ ;.*\\$/ \\/' "$out/requirements.txt"
  uv tool run "$PIP_AUDIT" --strict --disable-pip --require-hashes -r "$out/requirements.txt" >"$out/pip-audit.txt" 2>&1
  code=$?
  # pip-audit exits 1 for a failure too: only its own report line means findings.
  [ "$code" -ne 1 ] || grep -q '^Found [0-9]* known vulnerabilit' "$out/pip-audit.txt" || code=2
  result pip-audit "$code"
else
  result pip-audit 2
fi

echo "npm audit (frontend/package-lock.json)"
(cd frontend && npm audit --audit-level=high) >"$out/npm-audit.txt" 2>&1
code=$?
# npm exits 1 for a registry error too: only its own count line means findings.
[ "$code" -ne 1 ] || grep -qE '^[0-9]+ .*vulnerabilit|^# npm audit report' "$out/npm-audit.txt" || code=2
result "npm audit" "$code"

images=("$@")
if [ ${#images[@]} -eq 0 ]; then
  for app in hub kubernetes monitoring email calendar infra compliance secops assistant agents agents-shell; do
    image="omnikrux-$app:scan-$$"
    echo "building $image"
    if docker build -q --target "$app" -t "$image" . >"$out/build-$app.txt" 2>&1; then
      built+=("$image")
      images+=("$image")
    else
      result "build $app (see build-$app.txt)" 2
    fi
  done
fi

# Trivy reads a saved copy of each image, so it never gets the Docker socket.
trivy() {
  MSYS_NO_PATHCONV=1 docker run --rm -v "$CACHE:/root/.cache/trivy" -v "$host_out:/out" "$TRIVY" \
    image --input /out/image.tar --scanners vuln --no-progress --timeout 30m \
    --ignorefile /out/.trivyignore.yaml "$@"
}

for image in "${images[@]}"; do
  name="${image%:scan-$$}"
  name="${name//[^A-Za-z0-9._-]/_}"
  echo "Trivy $image"
  if ! docker save -o "$out/image.tar" "$image"; then
    result "$image" 2
    continue
  fi
  trivy --severity HIGH,CRITICAL --exit-code 3 >"$out/trivy-$name.txt" 2>&1
  result "trivy $name" $? 3
  trivy --format cyclonedx --output "/out/sbom-$name.cdx.json" >"$out/sbom-$name.log" 2>&1 ||
    result "sbom $name (see sbom-$name.log)" 2
  rm -f "$out/image.tar"
done

echo
printf '%s\n' "${summary[@]}" | tee "$out/summary.txt"
echo "Details and SBOMs: $out/"
exit "$status"
