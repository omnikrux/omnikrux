#!/bin/sh
# A small local Kubernetes cluster to look around in: three apps that work and four that are
# broken on purpose. Run it in the folder install.sh made ("omnikrux"), with OmniKrux running.
#   sh sample-cluster.sh           add it, it shows up in OmniKrux as the cluster "Sample"
#   sh sample-cluster.sh remove    remove it
# It needs kind, which it does not download. It writes its own kubeconfig file and never touches
# yours (~/.kube/config), your current context or another cluster.
set -eu

CLUSTER=omnikrux-sample
NODE=$CLUSTER-control-plane
NODE_IMAGE=kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5
FILE=sample-kubeconfig.yaml
IN_HUB=/data/sample-kubeconfig.yaml

say() { printf '%s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }

# Docker's Windows shell must not rewrite the paths inside the containers.
hub() { MSYS_NO_PATHCONV=1 docker compose exec -T hub "$@"; }

# The kubeconfig files .env already lists, without the sample's own.
others() { sed -n 's/^OMNIKRUX_KUBECONFIG=//p' .env | tr -d '\r' | tr ':' '\n' | grep -vx "$IN_HUB" | paste -sd: -; }

# Sets OMNIKRUX_KUBECONFIG in .env to $1; with nothing, drops the line.
set_paths() {
  # Status 1 is "no line left"; above that the copy is not whole and .env stays as it is.
  grep -v '^OMNIKRUX_KUBECONFIG=' .env >.env.sample || [ $? -eq 1 ] || fail "Could not rewrite .env."
  [ -z "$1" ] || printf 'OMNIKRUX_KUBECONFIG=%s\n' "$1" >>.env.sample
  mv .env.sample .env
}

# Hands $FILE to the hub and makes it read its kubeconfig files again.
to_hub() {
  hub sh -c "umask 077; cat >$IN_HUB" <"$FILE" || fail "Could not copy the kubeconfig into the hub."
  # One start only: every start of an unclaimed hub logs a new setup code.
  docker compose up -d --no-build --no-deps --force-recreate hub </dev/null >/dev/null 2>&1 ||
    fail "Could not restart the hub."
  tries=0
  until hub python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/api/health')" </dev/null >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -lt 60 ] || fail "The hub does not answer: check \"docker compose logs hub\"."
    sleep 2
  done
}

remove() {
  if hub test -f "$IN_HUB" </dev/null; then
    # An empty file first: the hub forgets a cluster only when every file it lists can be read.
    printf 'apiVersion: v1\nkind: Config\nclusters: []\nusers: []\ncontexts: []\n' >"$FILE"
    kept=$(others)
    [ "$kept" != /kube/config ] || kept=""
    [ -n "$kept" ] || hub test -r /kube/config </dev/null || set_paths "$IN_HUB"
    to_hub
    hub rm -f "$IN_HUB" </dev/null
    set_paths "$kept"
    docker compose up -d --no-build --no-deps hub </dev/null >/dev/null 2>&1 || fail "Could not start the hub."
  fi
  command -v kind >/dev/null 2>&1 || fail "kind is not installed, so the cluster \"$CLUSTER\" could not be deleted."
  # Without --kubeconfig kind would edit ~/.kube/config.
  kind delete cluster --name "$CLUSTER" --kubeconfig "$FILE" </dev/null
  rm -f "$FILE"
  say "The sample cluster is removed."
}

manifests() {
  cat <<'YAML'
apiVersion: v1
kind: Namespace
metadata: {name: shop}
---
# Works: a web server, two copies.
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  replicas: 2
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: nginx
          image: nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
          ports: [{containerPort: 80}]
          resources: {requests: {cpu: 50m, memory: 32Mi}, limits: {cpu: 200m, memory: 64Mi}}
          readinessProbe: {httpGet: {path: /, port: 80}}
---
apiVersion: v1
kind: Service
metadata: {name: web, namespace: shop}
spec:
  selector: {app: web}
  ports: [{port: 80}]
---
# Works: a cache.
apiVersion: apps/v1
kind: Deployment
metadata: {name: cache, namespace: shop}
spec:
  selector: {matchLabels: {app: cache}}
  template:
    metadata: {labels: {app: cache}}
    spec:
      containers:
        - name: redis
          image: redis:7.4-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe
          resources: {requests: {cpu: 50m, memory: 32Mi}, limits: {memory: 128Mi}}
---
# Works: a worker that writes a log line every few seconds.
apiVersion: apps/v1
kind: Deployment
metadata: {name: worker, namespace: shop}
spec:
  selector: {matchLabels: {app: worker}}
  template:
    metadata: {labels: {app: worker}}
    spec:
      containers:
        - name: worker
          image: busybox:1.36@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
          command: [sh, -c, "i=0; while true; do i=$((i+1)); echo \"order $i packed\"; sleep 5; done"]
          resources: {requests: {cpu: 10m, memory: 8Mi}}
---
# Broken: the image tag does not exist, so the pod cannot pull it.
apiVersion: apps/v1
kind: Deployment
metadata: {name: search, namespace: shop}
spec:
  selector: {matchLabels: {app: search}}
  template:
    metadata: {labels: {app: search}}
    spec:
      containers:
        - name: search
          image: nginx:1.27-alpnie
          resources: {requests: {cpu: 10m, memory: 16Mi}}
---
# Broken: it stops with an error right after it starts, again and again.
apiVersion: apps/v1
kind: Deployment
metadata: {name: payments, namespace: shop}
spec:
  selector: {matchLabels: {app: payments}}
  template:
    metadata: {labels: {app: payments}}
    spec:
      containers:
        - name: payments
          image: busybox:1.36@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
          command: [sh, -c, "echo 'error: PAYMENT_URL is not set' >&2; exit 1"]
          resources: {requests: {cpu: 10m, memory: 8Mi}}
---
# Broken: it asks for more memory than any node here has, so it is never scheduled.
apiVersion: apps/v1
kind: Deployment
metadata: {name: reports, namespace: shop}
spec:
  selector: {matchLabels: {app: reports}}
  template:
    metadata: {labels: {app: reports}}
    spec:
      containers:
        - name: reports
          image: busybox:1.36@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662
          command: [sleep, infinity]
          resources: {requests: {cpu: 100m, memory: 500Gi}}
---
# Broken: the ready check asks for a page the server does not have.
apiVersion: apps/v1
kind: Deployment
metadata: {name: checkout, namespace: shop}
spec:
  selector: {matchLabels: {app: checkout}}
  template:
    metadata: {labels: {app: checkout}}
    spec:
      containers:
        - name: nginx
          image: nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
          resources: {requests: {cpu: 10m, memory: 16Mi}}
          readinessProbe: {httpGet: {path: /ready, port: 80}}
YAML
}

add() {
  if ! command -v kind >/dev/null 2>&1; then
    say "The sample cluster needs kind, a tool that runs Kubernetes inside Docker: install it from https://kind.sigs.k8s.io/docs/user/quick-start/ and run this again."
    return 0
  fi
  grep -q OMNIKRUX_KUBECONFIG docker-compose.yml ||
    fail "This docker-compose.yml is older than the sample cluster: delete it, run install.sh again, then this."
  say "Creating the sample cluster \"$CLUSTER\". The first time it downloads about 430 MB and it uses about 900 MB of memory while it runs."

  # An old file would be merged into, giving two "Sample" entries.
  rm -f "$FILE"
  if kind get clusters </dev/null 2>/dev/null | grep -qx "$CLUSTER"; then
    kind export kubeconfig --name "$CLUSTER" --kubeconfig "$FILE" </dev/null
  else
    # On Linux without Docker Desktop, containers cannot reach the host's 127.0.0.1: publish the
    # API on Docker's own bridge address, which only this machine and its containers use.
    address=127.0.0.1
    if [ "$(uname)" = Linux ] && ! docker info -f '{{.OperatingSystem}}' </dev/null | grep -q 'Docker Desktop'; then
      address=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}' </dev/null)
    fi
    printf 'kind: Cluster\napiVersion: kind.x-k8s.io/v1alpha4\nnetworking:\n  apiServerAddress: %s\n' "$address" |
      kind create cluster --name "$CLUSTER" --image "$NODE_IMAGE" --config - --kubeconfig "$FILE" --wait 120s
  fi
  # The context's name is the cluster's name in OmniKrux.
  sed "s/kind-$CLUSTER\$/Sample/" "$FILE" >"$FILE.new"
  mv "$FILE.new" "$FILE"

  # The node brings its own kubectl. A new namespace takes a moment to be ready for pods.
  tries=0
  until manifests | MSYS_NO_PATHCONV=1 docker exec -i "$NODE" kubectl --kubeconfig /etc/kubernetes/admin.conf apply -f - >/dev/null 2>&1; do
    tries=$((tries + 1))
    [ "$tries" -lt 30 ] || fail "Could not create the sample apps."
    sleep 2
  done

  kept=$(others)
  set_paths "${kept:-/kube/config}:$IN_HUB"
  to_hub
  say ""
  say "In OmniKrux, open Kubernetes and pick the cluster \"Sample\", namespace shop. Four of its apps are broken: find out why."
  say "Remove it with:  cd \"$(pwd)\" && sh sample-cluster.sh remove"
}

main() {
  umask 077
  [ -f docker-compose.yml ] && [ -f .env ] ||
    fail "Run this in the folder install.sh made (omnikrux): it has docker-compose.yml and .env."
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed: https://docs.docker.com/get-docker/"
  [ -n "$(docker compose ps -q hub </dev/null)" ] || fail "OmniKrux is not running here: start it with install.sh first."
  case ${1:-add} in
    add) add ;;
    remove) remove ;;
    *) fail "Use: sh sample-cluster.sh [add|remove]" ;;
  esac
}

main "$@"
