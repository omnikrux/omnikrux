#!/usr/bin/env python3
"""The OmniKrux server program: once a minute it reads this server's numbers and sends them to
OmniKrux. It only reads. It opens no port, takes no command, runs as its own user and writes
nothing to disk. Standard library only, Python 3.6 or later.

Usage: omnikrux-server.py <OmniKrux address> [key file]
The key is read from the file (default /etc/omnikrux-server/key) and sent only in the
Authorization header, never in the address or a log line."""

import http.client
import ipaddress
import json
import os
import random
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = 1
PROGRAM = "1"
KEY_FILE = "/etc/omnikrux-server/key"
EVERY = 60
WAITS = (60, 120, 300)  # after one, two, three or more failures in a row
STATVFS_SECONDS = 5
# Only local disk file systems are asked: never a network share (it can hang), memory or a
# read-only image.
LOCAL_FS = {
    "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "jfs", "reiserfs", "bcachefs",
    "vfat", "exfat", "ntfs", "ntfs3", "hfsplus",
}  # fmt: skip
SKIP_NET = ("lo", "docker", "veth", "br-")
SKIP_BLOCK = ("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd")  # counted in their disks
SECTOR = 512
_asking = {}  # mount to the statvfs thread still running for it


def _read(root, name):
    try:
        with open(os.path.join(root, name), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def counters(root="/"):
    """The numbers that only mean something as a difference: processor time, network and disk
    bytes. Each is None when it cannot be read."""
    out = {"cpu": None, "rx": None, "tx": None, "read": None, "written": None}
    stat = _read(root, "proc/stat") or ""
    for line in stat.splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu" and len(parts) >= 5:
            ticks = [int(p) for p in parts[1:9]]
            idle = ticks[3] + (ticks[4] if len(ticks) > 4 else 0)
            out["cpu"] = (sum(ticks), idle)
            break
    net = _read(root, "proc/net/dev")
    if net is not None:
        rx = tx = 0
        for line in net.splitlines()[2:]:
            name, _, rest = line.partition(":")
            name, fields = name.strip(), rest.split()
            if len(fields) >= 9 and not name.startswith(SKIP_NET):
                rx, tx = rx + int(fields[0]), tx + int(fields[8])
        out["rx"], out["tx"] = rx, tx
    disks = _read(root, "proc/diskstats")
    if disks is not None:
        read = written = 0
        for line in disks.splitlines():
            fields = line.split()
            if len(fields) < 10 or fields[2].startswith(SKIP_BLOCK):
                continue
            if os.path.exists(os.path.join(root, "sys/block", fields[2])):  # a whole disk
                read, written = read + int(fields[5]) * SECTOR, written + int(fields[9]) * SECTOR
        out["read"], out["written"] = read, written
    return out


def rates(before, after, seconds):
    """Processor use in percent and bytes per second between two readings."""
    out = {}
    a, b = before.get("cpu"), after.get("cpu")
    total = b[0] - a[0] if a and b else 0
    out["cpu"] = round(100.0 * (1 - (b[1] - a[1]) / total), 2) if total > 0 else None
    for name in ("rx", "tx", "read", "written"):
        a, b = before.get(name), after.get(name)
        ok = a is not None and b is not None and b >= a and seconds > 0  # a counter reset: unknown
        out[name] = round((b - a) / seconds, 2) if ok else None
    return out


def memory(root="/"):
    """[used, total] bytes of memory and of swap, from /proc/meminfo."""
    values = {}
    for line in (_read(root, "proc/meminfo") or "").splitlines():
        name, _, rest = line.partition(":")
        number = _float(rest.split()[0]) if rest.split() else None
        if number is not None:
            values[name] = number * 1024
    total, available = values.get("MemTotal"), values.get("MemAvailable")
    mem = (
        [total - available, total] if total is not None and available is not None else [None, total]
    )
    swap_total, swap_free = values.get("SwapTotal"), values.get("SwapFree")
    swap = [swap_total - swap_free, swap_total] if swap_total is not None and swap_free is not None else [None, None]  # fmt: skip
    return mem, swap


def _unescape(path):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), path)


def _statvfs(path, answer):
    try:
        answer.append(os.statvfs(path))
    except OSError:
        pass


def disks(root="/", seconds=STATVFS_SECONDS):
    """Used and total bytes of each local disk file system. A mount that does not answer in
    `seconds` is left out, and not asked again while it still hangs."""
    out, seen = [], set()
    for line in (_read(root, "proc/mounts") or "").splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[2] not in LOCAL_FS or fields[0] in seen:
            continue
        seen.add(fields[0])  # a bind mount is the same disk
        mount = _unescape(fields[1])
        running = _asking.get(mount)
        if running is not None and running.is_alive():
            continue
        answer = []
        thread = threading.Thread(
            target=_statvfs, args=(os.path.join(root, mount.lstrip("/")), answer)
        )
        thread.daemon = True
        thread.start()
        thread.join(seconds)
        if thread.is_alive():
            _asking[mount] = thread
            continue
        _asking.pop(mount, None)
        if answer:
            s = answer[0]
            out.append({"mount": mount, "used": (s.f_blocks - s.f_bfree) * s.f_frsize, "total": s.f_blocks * s.f_frsize})  # fmt: skip
        if len(out) == 32:
            break
    return out


def temperatures(root="/"):
    out = []
    base = os.path.join(root, "sys/class/hwmon")
    try:
        chips = sorted(os.listdir(base))
    except OSError:
        return out
    for chip in chips:
        folder = os.path.join(base, chip)
        chip_name = (_read(folder, "name") or chip).strip()
        try:
            files = sorted(f for f in os.listdir(folder) if re.match(r"temp\d+_input$", f))
        except OSError:
            continue
        for f in files:
            value = _float((_read(folder, f) or "").strip())
            if value is None:
                continue
            label = (_read(folder, f.replace("_input", "_label")) or f.split("_")[0]).strip()
            out.append({"name": chip_name + " " + label, "c": round(value / 1000, 1)})
            if len(out) == 32:
                return out
    return out


def failed_services():
    try:
        done = subprocess.run(
            ["systemctl", "list-units", "--state=failed", "--plain", "--no-legend"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
            universal_newlines=True, check=False,  # noqa: UP021, text= is Python 3.7
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split()[0] for line in done.stdout.splitlines() if line.split()][:20]


def facts(root="/"):
    os_name = None
    for line in (_read(root, "etc/os-release") or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            os_name = line.partition("=")[2].strip().strip('"')
    stat = _read(root, "proc/stat") or ""
    cores = len(re.findall(r"^cpu\d+ ", stat, re.MULTILINE)) or None
    uptime = _float(((_read(root, "proc/uptime") or "").split() or [None])[0])
    kernel = (_read(root, "proc/sys/kernel/osrelease") or "").strip() or None
    return {"program": PROGRAM, "host": socket.gethostname(), "os": os_name, "kernel": kernel,
            "cores": cores, "uptime": uptime}  # fmt: skip


def load(root="/"):
    fields = (_read(root, "proc/loadavg") or "").split()
    return [_float(f) for f in fields[:3]] + [None] * (3 - len(fields[:3]))


def report(before, after, seconds, root="/"):
    """One report: the facts and every number, null where it could not be read."""
    mem, swap = memory(root)
    moved = rates(before, after, seconds)
    out = {"version": VERSION}
    out.update(facts(root))
    out.update({
        "cpu": moved["cpu"],
        "load": load(root),
        "memory": mem,
        "swap": swap,
        "disks": disks(root),
        "net": [moved["rx"], moved["tx"]],
        "io": [moved["read"], moved["written"]],
        "temperatures": temperatures(root),
        "failed_services": failed_services(),
    })  # fmt: skip
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect is an error: the key never goes to another address


def target(address):
    """The report address. https, or http only for this machine or a local network address."""
    parts = urllib.parse.urlsplit(address.strip())
    host = parts.hostname or ""
    if parts.scheme == "http":
        try:
            local = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host == "localhost" or host.endswith(".localhost")
        if not local:
            raise ValueError("Use an https address: plain http is only for a local address.")
    elif parts.scheme != "https" or not host:
        raise ValueError("The address must start with https://")
    return address.strip().rstrip("/") + "/server/report"


def send(url, key, body, opener):
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                 "User-Agent": "omnikrux-server/" + PROGRAM},
    )  # fmt: skip
    try:
        with opener.open(request, timeout=15) as answer:
            return answer.status, ""
    except urllib.error.HTTPError as e:
        try:
            said = e.read(300).decode("utf-8", "replace").strip()
        except (OSError, http.client.HTTPException):
            said = ""
        return e.code, said
    except (OSError, ValueError, http.client.HTTPException) as e:  # a proxy's odd answer too
        return None, type(e).__name__


def say(text):
    print(text, flush=True)  # to the journal; never the key


def main(argv):
    if len(argv) < 2:
        say("Usage: omnikrux-server.py <OmniKrux address> [key file]")
        return 2
    try:
        url = target(argv[1])
    except ValueError as e:
        say(str(e))
        return 2
    key = (_read("/", argv[2] if len(argv) > 2 else KEY_FILE) or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{43}$", key):
        say("The key file is missing or wrong. Install again with a new key.")
        return 2
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    offset = random.uniform(0, 10)  # servers started together do not all send at once
    before, at = counters(), time.monotonic()
    time.sleep(5)  # the first report comes soon, so the installer can tell it works
    failures, sent = 0, False
    while True:
        after, now = counters(), time.monotonic()
        status, why = send(url, key, report(before, after, now - at), opener)
        before, at = after, now  # a failed report is dropped, never sent again
        if status == 200:
            if not sent or failures:
                say("Report accepted by OmniKrux.")
            failures, sent = 0, True
            time.sleep(EVERY + offset)
            continue
        failures += 1
        say(
            "OmniKrux did not take the report ({}). {}".format(
                status or why, why if status else ""
            ).strip()
        )
        time.sleep(WAITS[min(failures, len(WAITS)) - 1] + offset)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except KeyboardInterrupt:
        sys.exit(0)
