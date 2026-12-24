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

FROM fetch AS plugins
ARG TARGETARCH
# Azure kubelogin v0.2.22, from the release's linux archive .sha256 files:
# https://github.com/Azure/kubelogin/releases/tag/v0.2.22
ARG KUBELOGIN_VERSION=0.2.22
ARG KUBELOGIN_AMD64_SHA256=716cbcb1880bca8f0e976b8917d06fcfe04de2c1e737eaaabbb26e2782330119
ARG KUBELOGIN_ARM64_SHA256=306a31d80af443d06fb71e04d2feaf65a6c9cf2e7e806e87b895b77fe2093ea6
# SDK 593.0.0, from Google's published component manifest:
# https://dl.google.com/dl/cloudsdk/channels/rapid/components-2.json
ARG GKE_PLUGIN_BUILD=20261030071842
ARG GKE_PLUGIN_AMD64_SHA256=b8d3bf3ebce3aff0146d85457146869ea66da7dc62d291e176cb88b6e73dd452
ARG GKE_PLUGIN_ARM64_SHA256=773ce0d886108cc47d19816449948b4187bc2b54bb26ec55729e2f34e3f45dcc
WORKDIR /tmp/plugins
# Both are static Go binaries, so they run on musl as they did on glibc.
RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) \
            kube_sha="$KUBELOGIN_AMD64_SHA256"; \
            gke_arch=x86_64; gke_sha="$GKE_PLUGIN_AMD64_SHA256" ;; \
        arm64) \
            kube_sha="$KUBELOGIN_ARM64_SHA256"; \
            gke_arch=arm; gke_sha="$GKE_PLUGIN_ARM64_SHA256" ;; \
        *) echo "Unsupported plugin architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o kubelogin.zip \
        "https://github.com/Azure/kubelogin/releases/download/v${KUBELOGIN_VERSION}/kubelogin-linux-${TARGETARCH}.zip"; \
    curl -fsSL --retry 3 -o gke-plugin.tar.gz \
        "https://dl.google.com/dl/cloudsdk/channels/rapid/components/google-cloud-sdk-gke-gcloud-auth-plugin-linux-${gke_arch}-${GKE_PLUGIN_BUILD}.tar.gz"; \
    printf '%s  %s\n' "$kube_sha" kubelogin.zip "$gke_sha" gke-plugin.tar.gz | sha256sum --strict -c -; \
    unzip -q kubelogin.zip; \
    tar -xzf gke-plugin.tar.gz bin/gke-gcloud-auth-plugin; \
    install -Dm755 "bin/linux_${TARGETARCH}/kubelogin" /out/kubelogin; \
    install -Dm755 bin/gke-gcloud-auth-plugin /out/gke-gcloud-auth-plugin

FROM fetch AS monitoring-tools
ARG TARGETARCH
# Helm 4.3.2, from the release's linux archive .sha256sum files:
# https://get.helm.sh/helm-v4.3.2-linux-amd64.tar.gz.sha256sum (and -linux-arm64)
ARG HELM_VERSION=4.3.2
ARG HELM_AMD64_SHA256=d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983
ARG HELM_ARM64_SHA256=df31cb61680ef728f82c770e5280dd565617bee6b039d37e85c677288be4bbb0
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
    case "${TARGETARCH}" in \
        amd64) helm_sha="$HELM_AMD64_SHA256" ;; \
        arm64) helm_sha="$HELM_ARM64_SHA256" ;; \
        *) echo "Unsupported Helm architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    kps="kube-prometheus-stack-${KPS_CHART_VERSION}.tgz"; \
    loki="loki-${LOKI_CHART_VERSION}.tgz"; \
    alloy="alloy-${ALLOY_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o helm.tar.gz \
        "https://get.helm.sh/helm-v${HELM_VERSION}-linux-${TARGETARCH}.tar.gz"; \
    curl -fsSL --retry 3 -o "$kps" \
        "https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-${KPS_CHART_VERSION}/kube-prometheus-stack-${KPS_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o "$loki" \
        "https://github.com/grafana/helm-charts/releases/download/helm-loki-${LOKI_CHART_VERSION}/loki-${LOKI_CHART_VERSION}.tgz"; \
    curl -fsSL --retry 3 -o "$alloy" \
        "https://github.com/grafana/helm-charts/releases/download/alloy-${ALLOY_CHART_VERSION}/alloy-${ALLOY_CHART_VERSION}.tgz"; \
    printf '%s  %s\n' "$helm_sha" helm.tar.gz "$KPS_CHART_SHA256" "$kps" "$LOKI_CHART_SHA256" "$loki" "$ALLOY_CHART_SHA256" "$alloy" | sha256sum --strict -c -; \
    tar -xzf helm.tar.gz "linux-${TARGETARCH}/helm" "linux-${TARGETARCH}/LICENSE"; \
    install -Dm755 "linux-${TARGETARCH}/helm" /out/helm; \
    install -Dm644 "linux-${TARGETARCH}/LICENSE" /out/licenses/helm/LICENSE; \
    install -Dm644 -t /out/charts "$kps" "$loki" "$alloy"

FROM fetch AS cloud-tools
ARG TARGETARCH
# OpenTofu 1.13.10, from the release's SHA256SUMS file:
# https://github.com/opentofu/opentofu/releases/tag/v1.13.10
ARG TOFU_VERSION=1.13.10
ARG TOFU_AMD64_SHA256=f606b6117ee03177374806d56d580bde7b512aff69f86d2b9f3148dced4ca375
ARG TOFU_ARM64_SHA256=9dcdabf93c5209feaa35a7bb6d41f4d71b0880c4c4dfaf275d612f5b6facc28a
WORKDIR /tmp/cloud-tools
RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) tofu_sha="$TOFU_AMD64_SHA256" ;; \
        arm64) tofu_sha="$TOFU_ARM64_SHA256" ;; \
        *) echo "Unsupported OpenTofu architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o tofu.tar.gz \
        "https://github.com/opentofu/opentofu/releases/download/v${TOFU_VERSION}/tofu_${TOFU_VERSION}_linux_${TARGETARCH}.tar.gz"; \
    printf '%s  %s\n' "$tofu_sha" tofu.tar.gz | sha256sum --strict -c -; \
    tar -xzf tofu.tar.gz tofu LICENSE; \
    install -Dm755 tofu /out/tofu; \
    install -Dm644 LICENSE /out/licenses/tofu/LICENSE

FROM fetch AS security-tools
ARG TARGETARCH
# Trivy 0.76.2 (2026-11-05) and cosign 3.1.6 (2026-11-25), from the releases' checksum files:
# https://github.com/aquasecurity/trivy/releases/tag/v0.76.2 (trivy_0.76.2_checksums.txt)
# https://github.com/sigstore/cosign/releases/tag/v3.1.6 (cosign_checksums.txt)
# Kyverno CLI 1.19.2 (2026-10-20), the last that runs both ClusterPolicy and ValidatingPolicy: https://github.com/kyverno/kyverno/releases/tag/v1.19.2 (checksums.txt)
ARG TRIVY_VERSION=0.76.2
ARG TRIVY_AMD64_SHA256=bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf
ARG TRIVY_ARM64_SHA256=ab9d51f86e6a5fb936f605faff6b593ac51bc378fff4d3e8b9d58358b9c367c3
ARG COSIGN_VERSION=3.1.6
ARG COSIGN_AMD64_SHA256=318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6
ARG COSIGN_ARM64_SHA256=bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334
ARG KYVERNO_VERSION=1.19.2
ARG KYVERNO_AMD64_SHA256=357eaf1df8bc24ddd5a73979fadeaae6a032e8710f11af264229756e4956bf4a
ARG KYVERNO_ARM64_SHA256=250f2a02f143d5c6425e686b13c130d3a3ba7372dba6a7210d599d1b0dd12e92
WORKDIR /tmp/security-tools
RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) trivy_sha="$TRIVY_AMD64_SHA256"; trivy_os="Linux-64bit"; cosign_sha="$COSIGN_AMD64_SHA256"; \
            kyverno_sha="$KYVERNO_AMD64_SHA256"; kyverno_os="x86_64" ;; \
        arm64) trivy_sha="$TRIVY_ARM64_SHA256"; trivy_os="Linux-ARM64"; cosign_sha="$COSIGN_ARM64_SHA256"; \
            kyverno_sha="$KYVERNO_ARM64_SHA256"; kyverno_os="arm64" ;; \
        *) echo "Unsupported Trivy architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 3 -o trivy.tar.gz \
        "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_${trivy_os}.tar.gz"; \
    curl -fsSL --retry 3 -o cosign \
        "https://github.com/sigstore/cosign/releases/download/v${COSIGN_VERSION}/cosign-linux-${TARGETARCH}"; \
    curl -fsSL --retry 3 -o kyverno.tar.gz \
        "https://github.com/kyverno/kyverno/releases/download/v${KYVERNO_VERSION}/kyverno-cli_v${KYVERNO_VERSION}_linux_${kyverno_os}.tar.gz"; \
    printf '%s  %s\n' "$trivy_sha" trivy.tar.gz "$cosign_sha" cosign "$kyverno_sha" kyverno.tar.gz | sha256sum --strict -c -; \
    tar -xzf trivy.tar.gz trivy LICENSE; \
    install -Dm755 trivy /out/trivy; \
    install -Dm644 LICENSE /out/licenses/trivy/LICENSE; \
    install -Dm755 cosign /out/cosign; \
    tar -xzf kyverno.tar.gz kyverno LICENSE; \
    install -Dm755 kyverno /out/kyverno; \
    install -Dm644 LICENSE /out/licenses/kyverno/LICENSE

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
COPY --from=plugins /out/kubelogin /out/gke-gcloud-auth-plugin /usr/local/bin/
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
