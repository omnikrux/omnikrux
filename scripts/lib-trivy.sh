# Shared by scan.sh and check-image.sh (sourced): the pinned Trivy, its cache volume, and one
# scan of a saved image. Pinned, at least two weeks old when chosen.
TRIVY=aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb
CACHE=omnikrux-scan-cache

# trivy_scan HOST_DIR ARGS...: scans HOST_DIR/image.tar with HOST_DIR/.trivyignore.yaml.
trivy_scan() {
  local dir="$1"
  shift
  MSYS_NO_PATHCONV=1 docker run --rm -v "$CACHE:/root/.cache/trivy" -v "$dir:/out" "$TRIVY" \
    image --input /out/image.tar --no-progress --timeout 30m \
    --ignorefile /out/.trivyignore.yaml "$@"
}
