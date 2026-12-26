#!/bin/sh
# Installs the OmniKrux server program: it reads this server's numbers once a minute and sends
# them to OmniKrux. It opens no port, takes no command and runs as its own user, not root.
#   Install or update:  sudo sh omnikrux-server.sh
#   Remove everything:  sudo sh omnikrux-server.sh remove
# The key is asked on the terminal (or read from OMNIKRUX_KEY). Running it again updates the
# program and keeps the key.
set -eu

ADDRESS=__OMNIKRUX_ADDRESS__
USER_NAME=omnikrux-server
LIB=/usr/local/lib/omnikrux-server
ETC=/etc/omnikrux-server
UNIT=/etc/systemd/system/omnikrux-server.service

fail() {
    echo "$*" >&2
    exit 1
}

[ "$(id -u)" = 0 ] || fail "Run this as root: sudo sh $0"
if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
    fail "This server does not run systemd. Nothing was changed."
fi

if [ "${1:-}" = remove ]; then
    systemctl disable --now omnikrux-server.service >/dev/null 2>&1 || true
    rm -f "$UNIT"
    systemctl daemon-reload
    rm -rf "$LIB" "$ETC"
    if id "$USER_NAME" >/dev/null 2>&1; then userdel "$USER_NAME"; fi
    if getent group "$USER_NAME" >/dev/null 2>&1; then groupdel "$USER_NAME"; fi
    echo "The OmniKrux server program and its key are removed. Delete the server in OmniKrux too."
    exit 0
fi

PYTHON=$(command -v python3 || true)
if [ -z "$PYTHON" ] || ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 6))'; then
    fail "This server needs Python 3.6 or later (python3). Nothing was changed."
fi
case "$PYTHON" in
    /*) ;;
    *) fail "python3 is not at a full path. Nothing was changed." ;;
esac
case "$PYTHON" in
    *[!A-Za-z0-9/._-]*) fail "python3 is at a path the service cannot use. Nothing was changed." ;;
esac
command -v curl >/dev/null 2>&1 || fail "This needs curl. Nothing was changed."

KEY=${OMNIKRUX_KEY:-}
HAVE=
[ -s "$ETC/key" ] && HAVE=1
trap 'exit 130' INT TERM  # Ctrl+C ends the script; exit runs the EXIT cleanup
if [ -z "$KEY" ] && [ -r /dev/tty ] && [ -w /dev/tty ]; then
    if [ -n "$HAVE" ]; then
        printf 'Paste a new key from OmniKrux, or press Enter to keep the one it has (it stays hidden): ' >/dev/tty
    else
        printf 'Paste the key OmniKrux showed you (it stays hidden), then press Enter: ' >/dev/tty
    fi
    trap 'stty echo </dev/tty 2>/dev/null || true' EXIT
    stty -echo </dev/tty
    IFS= read -r KEY </dev/tty || true
    stty echo </dev/tty
    echo >/dev/tty
fi
KEEP=
if [ -z "$KEY" ]; then
    [ -n "$HAVE" ] || fail "Run this in a terminal and give the key. Nothing was changed."
    KEEP=1
    echo "Updating the program. The key stays."
fi
if [ -z "$KEEP" ]; then
    case "$KEY" in
        *[!A-Za-z0-9_-]*) fail "That is not a key from OmniKrux. Nothing was changed." ;;
    esac
    [ "${#KEY}" -eq 43 ] || fail "That is not a key from OmniKrux. Nothing was changed."
fi

case "$ADDRESS" in
    http://*) echo "Warning: $ADDRESS is not HTTPS. Without HTTPS, someone on the same network could change this program. Use HTTPS when you can." >&2 ;;
esac

TMP=$(mktemp)
trap 'rm -f "$TMP"; stty echo </dev/tty 2>/dev/null || true' EXIT
curl -fsS --max-redirs 0 --proto '=https,http' -o "$TMP" "$ADDRESS/server/omnikrux-server.py" ||
    fail "Could not get the program from $ADDRESS. Nothing was changed."
"$PYTHON" -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$TMP" ||
    fail "The program from $ADDRESS is not whole. Nothing was changed."

if ! getent group "$USER_NAME" >/dev/null 2>&1; then groupadd --system "$USER_NAME"; fi
if ! id "$USER_NAME" >/dev/null 2>&1; then
    NOLOGIN=$(command -v nologin || echo /bin/false)
    useradd --system --gid "$USER_NAME" --no-create-home --home-dir /nonexistent \
        --shell "$NOLOGIN" "$USER_NAME"
fi
install -d -m 0755 "$LIB"
install -m 0644 "$TMP" "$LIB/omnikrux-server.py"
install -d -m 0750 -g "$USER_NAME" "$ETC"
if [ -z "$KEEP" ]; then
    # printf is built into the shell: the key is never on a command line
    (umask 077 && printf '%s\n' "$KEY" >"$ETC/key.new")
    chgrp "$USER_NAME" "$ETC/key.new"
    chmod 0640 "$ETC/key.new"
    mv "$ETC/key.new" "$ETC/key"
fi

cat >"$UNIT" <<UNIT_FILE
[Unit]
Description=OmniKrux server program (sends this server's numbers to OmniKrux)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
Group=$USER_NAME
ExecStart=$PYTHON $LIB/omnikrux-server.py $ADDRESS
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
MemoryMax=64M
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT_FILE
chmod 0644 "$UNIT"

SINCE=$(date '+%Y-%m-%d %H:%M:%S')
systemctl daemon-reload
systemctl enable omnikrux-server.service >/dev/null 2>&1
systemctl restart omnikrux-server.service
echo "Waiting for OmniKrux to take the first report..."
i=0
while [ "$i" -lt 30 ]; do
    if journalctl -u omnikrux-server.service --since "$SINCE" -o cat 2>/dev/null |
        grep -q "Report accepted"; then
        echo "Done: OmniKrux took the first report. It sends one every minute from now on."
        exit 0
    fi
    sleep 2
    i=$((i + 1))
done
echo "The program runs, but OmniKrux has not taken a report yet. What it said:" >&2
journalctl -u omnikrux-server.service --since "$SINCE" -o cat -n 5 2>/dev/null >&2 || true
exit 1
