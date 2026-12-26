# syntax=docker/dockerfile:1
# Ten images from one file: hub (the default target), kubernetes, monitoring, email, calendar,
# infra (the Cloud app), compliance, secops (the Security app), assistant, agents (the agent
# terminal app) and agents-shell (the agent terminal's shell, which holds no OmniKrux code).
# Every runtime image is Alpine, runs as uid and gid 10001 (the same ids as every earlier
# image, so old volumes keep working) and shares the base and Python dependency layers.
# Base images are pinned by tag and digest, each at least two weeks old when chosen.
ARG PYTHON_IMAGE=python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
ARG ALPINE_IMAGE=alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
ARG NODE_IMAGE=node:22.23.5-alpine3.24@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a

FROM ${NODE_IMAGE} AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
# Each image gets its own UI bundle from dist/<app>/. shortcut: until the UI is split into
# dist/{hub,kubernetes,monitoring,email,calendar,infra,compliance,secops,assistant,agents}/ (X4), the hub serves the whole build and the apps none.
RUN set -eu; mkdir /ui; \
    for app in hub kubernetes monitoring email calendar infra compliance secops assistant agents; do \
        if [ -d "dist/$app" ]; then cp -r "dist/$app" "/ui/$app"; else mkdir "/ui/$app"; fi; \
    done; \
    if [ ! -d dist/hub ]; then rm -rf /ui/hub && cp -r dist /ui/hub; fi

# Download stages: curl and coreutils (sha256sum --strict) stay here, never in a runtime image.
FROM --platform=$BUILDPLATFORM ${ALPINE_IMAGE} AS fetch
RUN apk add --no-cache curl coreutils

FROM fetch AS pip-wheel
# pip 26.3 (2026-11-02), the one wheel the agent terminal's pip is replaced with. The base
# image ships 25.0.1, which has six known holes (fixed from 26.2). Hash from PyPI:
# https://pypi.org/project/pip/26.3/#files
ARG PIP_VERSION=26.3
ARG PIP_SHA256=f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13
RUN set -eu; mkdir /out; \
    curl -fsSL --retry 3 -o "/out/pip-${PIP_VERSION}-py3-none-any.whl" \
        "https://files.pythonhosted.org/packages/07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/pip-${PIP_VERSION}-py3-none-any.whl"; \
    echo "${PIP_SHA256}  /out/pip-${PIP_VERSION}-py3-none-any.whl" | sha256sum -c --strict -

# The five Go tools (Helm, OpenTofu, Trivy, cosign, Kyverno CLI) are built here from their official
# source: on 2026-12-26 no official build had every fix (35 HIGH findings). Same tool versions,
# Go 1.27.5, and only the flagged libraries raised. Go back to the official files as soon as an
# official release at least two weeks old scans clean.
FROM fetch AS go-toolchain
ARG BUILDARCH
# Go 1.27.5 (2026-12-08), the archive sums at https://go.dev/dl/
ARG GO_VERSION=1.27.5
ARG GO_AMD64_SHA256=174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91
ARG GO_ARM64_SHA256=6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb
# Fixed library versions, shared by more than one tool.
ARG GO_XNET=golang.org/x/net@v0.64.0
ARG GO_COMPRESS=github.com/klauspost/compress@v1.20.2
ARG GO_JOSE=github.com/go-jose/go-jose/v4@v4.1.6
WORKDIR /tmp
RUN set -eu; \
    case "${BUILDARCH}" in \
        amd64) go_sha="$GO_AMD64_SHA256" ;; \
        arm64) go_sha="$GO_ARM64_SHA256" ;; \
        *) echo "Unsupported Go build architecture: ${BUILDARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o go.tar.gz "https://go.dev/dl/go${GO_VERSION}.linux-${BUILDARCH}.tar.gz"; \
    printf '%s  %s\n' "$go_sha" go.tar.gz | sha256sum --strict -c -; \
    tar -xzf go.tar.gz -C /usr/local; \
    rm go.tar.gz; \
    apk add --no-cache git
ENV PATH="/usr/local/go/bin:$PATH" GOTOOLCHAIN=local CGO_ENABLED=0 GOOS=linux
# build-go-tool REPOSITORY TAG COMMIT PACKAGE NAME LDFLAGS [MODULE@VERSION ...]
# Clones the tag, refuses any other commit than the pinned one, raises the named libraries when
# older (never lowers one), builds /out/NAME for $GOARCH and leaves no source or cache behind.
# In LDFLAGS, @DATE@ is the commit's date.
COPY --chmod=755 <<'EOF' /usr/local/bin/build-go-tool
#!/bin/sh
set -eu
repository=$1 tag=$2 commit=$3 package=$4 name=$5 ldflags=$6
shift 6
case "${GOARCH:-}" in
    amd64 | arm64) ;;
    *) echo "Unsupported architecture: ${GOARCH:-unset}" >&2; exit 1 ;;
esac
export GOMODCACHE=/tmp/go/mod GOCACHE=/tmp/go/build
started=$(date +%s)
git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" "https://github.com/$repository" /tmp/go/src
cd /tmp/go/src
if [ "$(git rev-parse HEAD)" != "$commit" ]; then
    echo "$repository $tag is not commit $commit" >&2
    exit 1
fi
raise=""
for want in "$@"; do
    have=$(go list -m -f '{{.Version}}' "${want%@*}")
    lowest=$(printf '%s\n%s\n' "$have" "${want#*@}" | sort -V | head -n 1)
    if [ "$have" != "${want#*@}" ] && [ "$lowest" = "$have" ]; then
        raise="$raise $want"
    fi
done
# shellcheck disable=SC2086
# The package too: a raised library can need go.sum lines for packages the tool did not use before.
[ -z "$raise" ] || go get "$package" $raise
# Only go.mod and go.sum may differ from the tag. Unmarked, Go adds "+dirty" to the version (cosign prints it).
git update-index --assume-unchanged go.mod go.sum
date=$(TZ=UTC git log -1 --date=format-local:%Y-%m-%dT%H:%M:%SZ --format=%cd)
ldflags=$(printf '%s' "$ldflags" | sed "s/@DATE@/$date/g")
go build -p 4 -trimpath -ldflags "$ldflags" -o "/out/$name" "$package"
install -Dm644 LICENSE "/out/licenses/$name/LICENSE"
[ ! -f NOTICE ] || install -Dm644 NOTICE "/out/licenses/$name/NOTICE"
cd /
rm -rf /tmp/go
echo "built $name $tag (raised:${raise:- nothing}) in $(($(date +%s) - started)) s"
EOF

FROM go-toolchain AS monitoring-tools
ARG TARGETARCH
ARG HELM_VERSION=4.3.2
ARG HELM_COMMIT=8346aaa55e7161f7c547212d0a87f01367976727
# kube-prometheus-stack 93.1.1 (app v0.95.1), the archive's digest in
# https://prometheus-community.github.io/helm-charts/index.yaml
ARG KPS_CHART_VERSION=93.1.1
ARG KPS_CHART_SHA256=b34c1267e469ef1ab5d39028d682d6b106eca7e98231e3bf4c0faf9922875ae3
# loki 7.5.0 (app 3.6.16), the archive's digest in https://grafana.github.io/helm-charts/index.yaml
ARG LOKI_CHART_VERSION=7.5.0
ARG LOKI_CHART_SHA256=bb8b254a57afc6b31ab23a6061216760c91c8ad3499d340442398b88ec603ca8
# alloy 1.15.0 (app v1.21.3), the archive's digest in https://grafana.github.io/helm-charts/index.yaml
ARG ALLOY_CHART_VERSION=1.15.0
ARG ALLOY_CHART_SHA256=2ecc96c05004cc01a45ab23cb390194ad5259ec9d02b42bf148d4468d013aaa3
WORKDIR /tmp/monitoring-tools
RUN set -eu; \
    kps="kube-prometheus-stack-${KPS_CHART_VERSION}.tgz"; \
    loki="loki-${LOKI_CHART_VERSION}.tgz"; \
    alloy="alloy-${ALLOY_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o "$kps" \
        "https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-${KPS_CHART_VERSION}/kube-prometheus-stack-${KPS_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o "$loki" \
        "https://github.com/grafana/helm-charts/releases/download/helm-loki-${LOKI_CHART_VERSION}/loki-${LOKI_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o "$alloy" \
        "https://github.com/grafana/helm-charts/releases/download/alloy-${ALLOY_CHART_VERSION}/alloy-${ALLOY_CHART_VERSION}.tgz"; \
    printf '%s  %s\n' "$KPS_CHART_SHA256" "$kps" "$LOKI_CHART_SHA256" "$loki" "$ALLOY_CHART_SHA256" "$alloy" | sha256sum --strict -c -; \
    install -Dm644 -t /out/charts "$kps" "$loki" "$alloy"
# The flags of Helm's Makefile.
RUN GOARCH="$TARGETARCH" build-go-tool helm/helm "v${HELM_VERSION}" "$HELM_COMMIT" ./cmd/helm helm \
    "-w -s -X helm.sh/helm/v4/internal/version.version=v${HELM_VERSION} -X helm.sh/helm/v4/internal/version.metadata= -X helm.sh/helm/v4/internal/version.gitCommit=${HELM_COMMIT} -X helm.sh/helm/v4/internal/version.gitTreeState=clean" \
    "$GO_XNET"

FROM go-toolchain AS cloud-tools
ARG TARGETARCH
ARG TOFU_VERSION=1.13.10
ARG TOFU_COMMIT=4dcfb2efaaf7d3e95a92d1c10b7fd000e82bc51f
# The flags of OpenTofu's scripts/build.sh for a release (version.dev=no: not a -dev build).
# x/mod is flagged too: x/net brings 0.42.0, past the fixed 0.40.0.
RUN GOARCH="$TARGETARCH" build-go-tool opentofu/opentofu "v${TOFU_VERSION}" "$TOFU_COMMIT" ./cmd/tofu tofu \
    "-s -w -X github.com/opentofu/opentofu/version.dev=no" \
    "$GO_XNET" "$GO_COMPRESS" "$GO_JOSE" google.golang.org/grpc@v1.83.2

FROM go-toolchain AS security-tools
ARG TARGETARCH
ARG TRIVY_VERSION=0.76.2
ARG TRIVY_COMMIT=3f6334d223b52188324af3b9923b4249cd206652
ARG COSIGN_VERSION=3.1.6
# The official build's sums, read by scripts/get-cosign.sh, which signs our releases with it.
ARG COSIGN_AMD64_SHA256=318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6
ARG COSIGN_ARM64_SHA256=bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334
ARG COSIGN_COMMIT=252f10a80ba871152a12e5ee324ad1e02c85d079
# Kyverno CLI 1.19.2 is the last that runs both ClusterPolicy and ValidatingPolicy.
ARG KYVERNO_VERSION=1.19.2
ARG KYVERNO_COMMIT=e63308f1e16c05cd009ac4864be6ec25c66b49be
# One tool after another (separate stages would build at once), each with its release's flags.
# cosign's licence text already ships in licenses/cosign.
# Kyverno also gets rekor 1.5.4: 1.5.3 imports x/crypto/openpgp, which the x/crypto pulled in by x/net 0.64.0 lacks.
RUN set -eu; export GOARCH="$TARGETARCH"; \
    build-go-tool aquasecurity/trivy "v${TRIVY_VERSION}" "$TRIVY_COMMIT" ./cmd/trivy trivy \
        "-s -w -X github.com/aquasecurity/trivy/pkg/version/app.ver=${TRIVY_VERSION}" \
        "$GO_XNET" "$GO_COMPRESS"; \
    build-go-tool sigstore/cosign "v${COSIGN_VERSION}" "$COSIGN_COMMIT" ./cmd/cosign cosign \
        "-buildid= -X sigs.k8s.io/release-utils/version.gitVersion=v${COSIGN_VERSION} -X sigs.k8s.io/release-utils/version.gitCommit=${COSIGN_COMMIT} -X sigs.k8s.io/release-utils/version.gitTreeState=clean -X sigs.k8s.io/release-utils/version.buildDate=@DATE@" \
        "$GO_XNET" "$GO_COMPRESS"; \
    rm -r /out/licenses/cosign
# Its own layer, so a change here does not rebuild the other two.
RUN set -eu; GOARCH="$TARGETARCH" \
    build-go-tool kyverno/kyverno "v${KYVERNO_VERSION}" "$KYVERNO_COMMIT" ./cmd/cli/kubectl-kyverno kyverno \
        "-s -w -X github.com/kyverno/kyverno/pkg/version.BuildVersion=${KYVERNO_VERSION}" \
        "$GO_XNET" "$GO_COMPRESS" "$GO_JOSE" github.com/sigstore/rekor@v1.5.4

# The Python dependencies, built once for all the images. uv and its cache never reach them.
# shortcut: one venv for all apps, split it when an app's dependencies bring a CVE the others do not need.
FROM ${PYTHON_IMAGE} AS deps
COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
# Every locked package has a musllinux wheel, so nothing compiles here. The wheels' native
# libraries carry debug symbols nobody uses at run time: stripping them saves about 30 MB.
RUN --mount=type=cache,target=/root/.cache/uv set -eu; \
    apk add --no-cache binutils; \
    uv sync --frozen --no-dev --no-install-project; \
    find /app/.venv -type f -name '*.so*' -exec strip --strip-unneeded {} +; \
    rm -f /app/.venv/.lock /app/.venv/.gitignore

# The runtime base every image starts from. tini is PID 1: it forwards signals and reaps the
# helm and cloud plugin child processes. pip is dropped: nothing installs at run time.
# apk upgrade takes Alpine's security fixes that are newer than the pinned base image. A cached
# layer keeps the old packages: when scripts/scan.sh reports them, build with --no-cache.
FROM ${PYTHON_IMAGE} AS python
RUN set -eu; \
    apk upgrade --no-cache; \
    apk add --no-cache tini; \
    rm -rf /usr/local/lib/python3.12/site-packages/pip* /usr/local/lib/python3.12/ensurepip /usr/local/bin/pip*; \
    addgroup -g 10001 -S omnikrux; \
    adduser -u 10001 -G omnikrux -S -D -H -h /app -s /sbin/nologin omnikrux; \
    install -d -o omnikrux -g omnikrux /data; \
    rm -f /var/log/apk.log
# The notices of what is bundled (THIRD_PARTY.md names every tool, its licence and its source).
COPY licenses/ /usr/share/licenses/omnikrux/
COPY --from=deps /app/.venv /app/.venv
WORKDIR /app/backend
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/backend \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMNIKRUX_IN_CONTAINER=1 \
    OMNIKRUX_DATA_DIR=/data \
    OMNIKRUX_STATIC_DIR=/app/static
LABEL org.opencontainers.image.vendor="OmniKrux" \
      org.opencontainers.image.source="https://github.com/omnikrux/omnikrux" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
ENTRYPOINT ["/sbin/tini", "--"]
# Each image holds only its own code (and the shared code), owned by root and read-only to the
# app, so a change to one app's folder rebuilds only that app's image.

FROM python AS kubernetes
COPY --exclude=agents --exclude=hub --exclude=monitoring --exclude=email --exclude=calendar --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py backend/omnikrux ./omnikrux
# The pack contract reads the hub's path tables (omnikrux/hub/__init__.py, constants only).
COPY backend/omnikrux/hub/__init__.py ./omnikrux/hub/__init__.py
COPY --from=frontend /ui/kubernetes /app/static
LABEL org.opencontainers.image.title="omnikrux-kubernetes" \
      org.opencontainers.image.description="OmniKrux Kubernetes app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
EXPOSE 8082 30000-30019
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8082/api/health')"]
CMD ["python", "-m", "omnikrux.kubernetes"]

FROM python AS monitoring
COPY --from=monitoring-tools /out/helm /usr/local/bin/helm
COPY --from=monitoring-tools /out/charts /app/charts
COPY --from=monitoring-tools /out/licenses/ /usr/share/licenses/
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=email --exclude=calendar --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py \
    --exclude=logs --exclude=metrics --exclude=portforward --exclude=watch --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
# The pack contract reads the hub's path tables (omnikrux/hub/__init__.py, constants only).
COPY backend/omnikrux/hub/__init__.py ./omnikrux/hub/__init__.py
COPY --from=frontend /ui/monitoring /app/static
LABEL org.opencontainers.image.title="omnikrux-monitoring" \
      org.opencontainers.image.description="OmniKrux Monitoring app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
ENV OMNIKRUX_HELM_BINARY=/usr/local/bin/helm \
    OMNIKRUX_CHARTS_DIR=/app/charts
EXPOSE 8083
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8083/api/health')"]
CMD ["python", "-m", "omnikrux.monitoring"]

FROM python AS email
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=calendar --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py \
    --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/email /app/static
LABEL org.opencontainers.image.title="omnikrux-email" \
      org.opencontainers.image.description="OmniKrux Email app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8084
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8084/api/health')"]
CMD ["python", "-m", "omnikrux.email"]

FROM python AS calendar
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py \
    --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/calendar /app/static
LABEL org.opencontainers.image.title="omnikrux-calendar" \
      org.opencontainers.image.description="OmniKrux Calendar app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8085
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8085/api/health')"]
CMD ["python", "-m", "omnikrux.calendar"]

FROM python AS infra
# For code kept in the person's own Git repository.
RUN apk add --no-cache git && rm -f /var/log/apk.log
# Providers are fetched on first use into /data/providers (the volume: /tmp is mounted noexec)
# and reused from there.
COPY --from=cloud-tools /out/tofu /usr/local/bin/tofu
COPY --from=cloud-tools /out/licenses/ /usr/share/licenses/
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar \
    --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/infra /app/static
LABEL org.opencontainers.image.title="omnikrux-infra" \
      org.opencontainers.image.description="OmniKrux Cloud app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
ENV OMNIKRUX_TOFU=/usr/local/bin/tofu
EXPOSE 8086
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8086/api/health')"]
CMD ["python", "-m", "omnikrux.infra"]

FROM python AS compliance
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar \
    --exclude=infra --exclude=secops --exclude=assistant --exclude=main.py --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/compliance /app/static
LABEL org.opencontainers.image.title="omnikrux-compliance" \
      org.opencontainers.image.description="OmniKrux Compliance app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8087
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8087/api/health')"]
CMD ["python", "-m", "omnikrux.compliance"]

FROM python AS secops
COPY --from=security-tools /out/trivy /out/cosign /out/kyverno /usr/local/bin/
COPY --from=security-tools /out/licenses/ /usr/share/licenses/
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar \
    --exclude=infra --exclude=compliance --exclude=assistant --exclude=main.py --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/secops /app/static
LABEL org.opencontainers.image.title="omnikrux-secops" \
      org.opencontainers.image.description="OmniKrux Security app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8088
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/api/health')"]
CMD ["python", "-m", "omnikrux.secops"]

FROM python AS assistant
COPY --exclude=agents --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar \
    --exclude=infra --exclude=compliance --exclude=secops --exclude=main.py --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/assistant /app/static
LABEL org.opencontainers.image.title="omnikrux-assistant" \
      org.opencontainers.image.description="OmniKrux Assistant app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8089
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8089/api/health')"]
CMD ["python", "-m", "omnikrux.assistant"]

FROM python AS agents
COPY --exclude=hub --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar \
    --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py \
    --exclude=actions --exclude=logs --exclude=metrics --exclude=portforward --exclude=resources \
    --exclude=watch --exclude=stream_sessions.py --exclude=kube/source.py \
    --exclude=agents/server.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/agents /app/static
LABEL org.opencontainers.image.title="omnikrux-agents" \
      org.opencontainers.image.description="OmniKrux agent terminal app"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/health')"]
CMD ["python", "-m", "omnikrux.agents"]

# The agent terminal's shell: the person's own home and the vendors' programs, nothing of
# OmniKrux's but the small terminal server (standard library only). bash, curl and git for the
# vendors' installers and the agents' work; nano, vim, jq, less, ssh, make, node, npm and pip for
# everyday work (X173); libgcc, libstdc++ and ripgrep for the vendors' programs on musl.
FROM ${PYTHON_IMAGE} AS agents-shell
RUN set -eu; \
    apk upgrade --no-cache; \
    apk add --no-cache tini bash curl git ripgrep libgcc libstdc++ ca-certificates \
        nano vim jq less openssh-client make nodejs npm bash-completion unzip tar procps; \
    addgroup -g 10001 -S agent; \
    adduser -u 10001 -G agent -S -D -h /home/agent -s /bin/bash agent; \
    chmod 700 /home/agent; \
    rm -f /var/log/apk.log
# pip stays (people use it in the terminal), at the pinned release. No 25.0.1 stays anywhere:
# the old dist-info goes with the reinstall, and the wheel `python -m venv` seeds from is replaced.
ARG PIP_VERSION=26.3
COPY --from=pip-wheel /out/ /tmp/pip/
RUN set -eu; \
    whl="/tmp/pip/pip-${PIP_VERSION}-py3-none-any.whl"; \
    python "$whl/pip" install --no-index --no-deps --force-reinstall --no-compile "$whl"; \
    bundled=/usr/local/lib/python3.12/ensurepip; \
    rm -f "$bundled"/_bundled/pip-*.whl; \
    cp "$whl" "$bundled/_bundled/"; \
    sed -i "s/^_PIP_VERSION = .*/_PIP_VERSION = \"${PIP_VERSION}\"/" "$bundled/__init__.py"; \
    rm -rf /tmp/pip /root/.cache
COPY licenses/ /usr/share/licenses/omnikrux/
COPY backend/omnikrux/agents/server.py backend/omnikrux/agents/home.py backend/omnikrux/agents/bashrc /opt/agents/
# The person's own `apk`: first on PATH, works on a folder in their home, never on the system.
COPY --chmod=755 backend/omnikrux/agents/apk /opt/agents/bin/apk
ENV HOME=/home/agent \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.vendor="OmniKrux" \
      org.opencontainers.image.source="https://github.com/omnikrux/omnikrux" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      org.opencontainers.image.title="omnikrux-agents-shell" \
      org.opencontainers.image.description="OmniKrux agent terminal shell"
WORKDIR /home/agent
USER 10001:10001
VOLUME /home
EXPOSE 7681
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import socket; socket.create_connection(('127.0.0.1', 7681), 3).close()"]
ENTRYPOINT ["/sbin/tini", "--"]
CMD ["python", "-s", "/opt/agents/server.py"]

# The hub last: a plain `docker build .` builds it.
FROM python AS hub
# Nor the Kubernetes app's code: the hub only lends clusters, it never reads them.
COPY --exclude=agents --exclude=kubernetes --exclude=monitoring --exclude=email --exclude=calendar --exclude=infra --exclude=compliance --exclude=secops --exclude=assistant --exclude=main.py \
    --exclude=actions --exclude=exec --exclude=logs --exclude=metrics \
    --exclude=portforward --exclude=resources --exclude=watch \
    --exclude=stream_sessions.py --exclude=kube/source.py \
    backend/omnikrux ./omnikrux
COPY --from=frontend /ui/hub /app/static
# Every app's screens run in the hub's origin, so the hub serves them from its own release
COPY --from=frontend /ui /app/ui
# Where migrate-from-single finds the new volumes (owned by the user, so a fresh volume is too).
RUN install -d -o omnikrux -g omnikrux /migrate /migrate/hub /migrate/monitoring
LABEL org.opencontainers.image.title="omnikrux-hub" \
      org.opencontainers.image.description="OmniKrux hub: sign-in, settings and the app launcher"
# Bytecode at build time: the root filesystem is read-only at run time.
RUN python -m compileall -q omnikrux
USER 10001:10001
VOLUME /data
ENV OMNIKRUX_AZURE_DIR=/cloud/azure \
    OMNIKRUX_AWS_DIR=/cloud/aws \
    OMNIKRUX_GCLOUD_DIR=/cloud/gcloud \
    OMNIKRUX_OCI_DIR=/cloud/oci
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health')"]
CMD ["python", "-m", "omnikrux.hub"]
