#!/bin/sh
# Installs OmniKrux with Docker Compose on Linux and macOS. It makes a folder "omnikrux" here,
# gets docker-compose.yml, writes the join keys that are missing into .env, starts the apps and
# waits until the hub answers. Running it again keeps every key and every volume.
#   sh install.sh                        the hub and Kubernetes
#   sh install.sh monitoring calendar    add apps
#   sh install.sh all                    every app
#   sh install.sh --sample               also a small local cluster with broken apps to find (needs kind)
# Settings, as environment variables:
#   OMNIKRUX_REF    the branch or tag to install (default main)
#   OMNIKRUX_PORT   the port on this machine (default 8080)
set -eu

REPO=omnikrux/omnikrux
APPS="kubernetes monitoring email calendar infra compliance secops assistant agents"

say() { printf '%s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }

# The value .env holds for $1, empty when it has none.
in_env_file() {
  [ -f .env ] || return 0
  sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}$1[[:space:]]*=[[:space:]]*//p" .env |
    tail -n 1 | sed 's/[[:space:]]#.*//;s/[[:space:]]*$//' | tr -d "\"'\r"
}

# Adds NAME=value to .env unless it already has a value for NAME. Never changes a line.
add_to_env() {
  [ -z "$(in_env_file "$1")" ] || return 0
  # A file that does not end with a new line would glue the new key to the last one.
  [ ! -s .env ] || [ -z "$(tail -c 1 .env)" ] || printf '\n' >>.env
  printf '%s=%s\n' "$1" "$2" >>.env
}

# All the work is in a function, so a half downloaded script piped to sh runs nothing.
main() {
  sample=""
  n=$#
  while [ "$n" -gt 0 ]; do
    if [ "$1" = --sample ]; then sample=1; else set -- "$@" "$1"; fi
    shift
    n=$((n - 1))
  done
  for app in "$@"; do
    case " all $APPS " in
      *" $app "*) ;;
      *) fail "Unknown app \"$app\". Choose from: all $APPS." ;;
    esac
  done
  # Either would make Compose read another project's files instead of this folder's.
  [ -z "${COMPOSE_FILE:-}${COMPOSE_ENV_FILES:-}" ] || fail "Unset COMPOSE_FILE and COMPOSE_ENV_FILES, then run this again."

  command -v curl >/dev/null 2>&1 || fail "curl is needed."
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed: https://docs.docker.com/get-docker/"
  docker info >/dev/null 2>&1 </dev/null ||
    fail "Docker is not running, or this user may not use it: check \"docker info\"."
  docker compose version >/dev/null 2>&1 </dev/null || fail "Docker Compose v2 is needed."

  project=${COMPOSE_PROJECT_NAME:-omnikrux}
  dir=omnikrux
  ! grep -qs OMNIKRUX_JOIN_KEY docker-compose.yml ||
    fail "This is an OmniKrux folder: run this from the folder above it (cd ..), with this one named omnikrux."
  if [ ! -f "$dir/.env" ] &&
    [ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=hub </dev/null)" ]; then
    fail "OmniKrux is already installed from another folder: run this again from where you ran it first."
  fi

  # Apps this install already has are updated with it.
  apps="$*"
  for app in $(docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Names}}' </dev/null); do
    app=${app#"$project"-}
    app=${app%-*}
    case " $APPS " in *" $app "*) apps="$apps $app" ;; esac
  done
  apps=${apps:-kubernetes}
  [ -z "$sample" ] || apps="$apps kubernetes"
  chosen=""
  for app in $apps; do
    case "$chosen " in *" $app "*) ;; *) chosen="$chosen --profile $app" ;; esac
  done

  saved=""
  [ ! -d "$dir" ] || saved=$(cd "$dir" && in_env_file OMNIKRUX_PORT)
  port=${OMNIKRUX_PORT:-${saved:-8080}}
  hint="run again with OMNIKRUX_PORT=another, for example 8090"
  [ -z "$saved" ] || hint="change OMNIKRUX_PORT in $dir/.env"
  if [ -z "$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter label=com.docker.compose.service=hub </dev/null)" ]; then
    # curl exits 7 when nothing listens.
    code=0
    curl -s -o /dev/null --noproxy '*' --max-time 3 "http://127.0.0.1:$port/" || code=$?
    [ "$code" = 7 ] || fail "Port $port is taken: $hint."
  fi

  # Compose mounts ~/.kube for the Kubernetes app, so it must exist whichever apps are chosen.
  [ -d "$HOME/.kube" ] || mkdir -p "$HOME/.kube" # else Docker makes it, owned by root
  case "$chosen " in *" kubernetes "* | *" all "*) with_kube=1 ;; *) with_kube="" ;; esac
  if [ -z "$with_kube" ]; then
    :
  elif [ ! -f "$HOME/.kube/config" ]; then
    say "No kubeconfig at ~/.kube/config: OmniKrux starts without clusters, add them in Settings."
  elif [ "$(uname)" = Linux ] && [ -z "$(find -L "$HOME/.kube/config" -perm -004)" ]; then
    say "~/.kube/config is private, so the containers cannot read it: see https://omnikrux.com/docs/user/getting-started#linux-specifics"
  fi

  umask 077 # .env holds the keys: only this user may read it
  mkdir -p "$dir"
  # Whoever can write to the folder decides what Docker runs. Checked after mkdir, so one planted
  # while this ran is seen too. Under sudo, the person's own clone counts as theirs.
  { [ ! -L "$dir" ] &&
    [ -n "$(find "$dir" -prune -type d \( -user "$(id -u)" -o -user "${SUDO_UID:-$(id -u)}" \) ! -perm -002)" ]; } ||
    fail "The folder \"$dir\" is a link, or someone else can write to it: run this in a folder of your own (on WSL, one in your Linux home)."
  cd "$dir"
  source=$(in_env_file OMNIKRUX_SOURCE)
  saved=""
  case $source in *"#"*) saved=${source##*#} ;; esac
  ref=${OMNIKRUX_REF:-${saved:-main}}
  [ -z "$saved" ] || [ "$ref" = "$saved" ] ||
    fail "This install follows \"$saved\": for \"$ref\", change OMNIKRUX_SOURCE in $(pwd)/.env and delete docker-compose.yml."
  # curl would follow ".." out of the repository.
  case $ref in *..* | *[!A-Za-z0-9._/-]*) fail "Bad OMNIKRUX_REF." ;; esac
  if [ -f docker-compose.yml ]; then
    say "Using the docker-compose.yml in $(pwd)."
  else
    curl -fsSL -o docker-compose.yml.part "https://raw.githubusercontent.com/$REPO/$ref/docker-compose.yml" </dev/null ||
      fail "Could not download docker-compose.yml of \"$ref\"."
    mv docker-compose.yml.part docker-compose.yml
  fi

  touch .env
  chmod 600 .env
  # Without a clone next to it, Compose builds from the public repository.
  [ -f Dockerfile ] || add_to_env OMNIKRUX_SOURCE "https://github.com/$REPO.git#$ref"
  for name in OMNIKRUX_PORT OMNIKRUX_PORT_FORWARD_HOST OMNIKRUX_PORT_FORWARD_PORTS OMNIKRUX_IMAGES OMNIKRUX_TAG; do
    eval "value=\${$name:-}"
    [ -z "$value" ] || add_to_env "$name" "$value"
  done
  if [ -n "$with_kube" ] && [ "$(uname)" = Darwin ] && [ -z "$(in_env_file OMNIKRUX_PORT_FORWARD_HOST)" ] && ! ifconfig lo0 | grep -qwF 127.0.0.2; then
    add_to_env OMNIKRUX_PORT_FORWARD_HOST 127.0.0.1
    say "While a port-forward is open, other containers on this Mac can reach it. To stop that, run sudo ifconfig lo0 alias 127.0.0.2 yourself, remove OMNIKRUX_PORT_FORWARD_HOST from $(pwd)/.env and run this again (the alias is gone after a restart)."
  fi
  for app in $APPS; do
    name=OMNIKRUX_JOIN_KEY_$(say "$app" | tr '[:lower:]' '[:upper:]')
    [ -z "$(in_env_file "$name")" ] || continue
    key=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
    [ "${#key}" = 64 ] || fail "Could not make a random key."
    add_to_env "$name" "$key"
  done

  # Ready images, once they exist: set OMNIKRUX_IMAGES and Compose pulls instead of building.
  build=--build
  [ -z "$(in_env_file OMNIKRUX_IMAGES)${OMNIKRUX_IMAGES:-}" ] || build=""
  say "Starting OmniKrux. The first build takes several minutes."
  # shellcheck disable=SC2086
  docker compose $chosen up -d $build </dev/null || fail "Docker Compose could not start OmniKrux, see above. If an app is new, delete docker-compose.yml and run again."

  tries=0
  until curl -fs -o /dev/null --noproxy '*' --max-time 3 "http://127.0.0.1:$port/api/health"; do
    tries=$((tries + 1))
    [ "$tries" -lt 90 ] || fail "The hub does not answer yet: check \"docker compose logs hub\" in $(pwd)."
    sleep 2
  done
  say ""
  say "OmniKrux is at http://localhost:$port"
  say "On a new install it asks for the setup code. Read it with:"
  say "  cd \"$(pwd)\" && docker compose logs hub | grep \"Setup code\""

  [ -n "$sample" ] || return 0
  say ""
  if [ ! -f sample-cluster.sh ]; then
    curl -fsSL -o sample-cluster.sh.part "https://raw.githubusercontent.com/$REPO/$ref/scripts/sample-cluster.sh" </dev/null ||
      fail "Could not download sample-cluster.sh of \"$ref\"."
    mv sample-cluster.sh.part sample-cluster.sh
  fi
  sh sample-cluster.sh </dev/null
}

main "$@"
