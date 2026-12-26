"""M26: the server program reads made-up /proc and /sys folders, and the hub serves it and its
installer. The program itself runs on Python 3.6 and later, so it is checked for that too."""

import ast
import builtins
import http.server
import importlib.util
import shutil
import subprocess
import threading
import time
from collections import namedtuple
from pathlib import Path

import pytest

from omnikrux.hub.server_report import PROGRAM

SOURCE = PROGRAM / "omnikrux-server.py"
KEY = "k" * 43
spec = importlib.util.spec_from_file_location("omnikrux_server", SOURCE)
program = importlib.util.module_from_spec(spec)
spec.loader.exec_module(program)
Vfs = namedtuple("Vfs", "f_blocks f_bfree f_frsize")


def write(root: Path, files: dict) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


STAT = "cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 50 0 25 400 25 0 0 0\ncpu1 50 0 25 400 25 0 0 0\n"
STAT_LATER = "cpu  250 0 100 1550 100 0 0 0 0 0\ncpu0 1\ncpu1 1\n"
NET = (
    "Inter-|   Receive\n face |bytes\n"
    "    lo: 999 0 0 0 0 0 0 0 999 0 0 0 0 0 0 0\n"
    "  eth0: 1000 0 0 0 0 0 0 0 2000 0 0 0 0 0 0 0\n"
    "docker0: 5 0 0 0 0 0 0 0 5 0 0 0 0 0 0 0\n"
    "veth12: 5 0 0 0 0 0 0 0 5 0 0 0 0 0 0 0\n"
)
DISKSTATS = (
    "   8 0 sda 1 0 100 0 1 0 200 0 0 0 0\n"
    "   8 1 sda1 1 0 100 0 1 0 200 0 0 0 0\n"  # a partition: counted in sda
    "   7 0 loop0 1 0 999 0 1 0 999 0 0 0 0\n"
)


@pytest.fixture
def root(tmp_path):
    return write(
        tmp_path,
        {
            "proc/stat": STAT,
            "proc/net/dev": NET,
            "proc/diskstats": DISKSTATS,
            "sys/block/sda/size": "1",
            "sys/block/loop0/size": "1",
            "proc/meminfo": "MemTotal: 8000 kB\nMemFree: 1000 kB\nMemAvailable: 6000 kB\n"
            "SwapTotal: 2000 kB\nSwapFree: 1500 kB\n",
            "proc/loadavg": "0.50 0.40 0.30 1/200 1234\n",
            "proc/uptime": "3600.5 7000.0\n",
            "proc/sys/kernel/osrelease": "6.1.0-28-amd64\n",
            "etc/os-release": 'NAME="Debian"\nPRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\n',
            "sys/class/hwmon/hwmon0/name": "coretemp\n",
            "sys/class/hwmon/hwmon0/temp1_input": "51000\n",
            "sys/class/hwmon/hwmon0/temp1_label": "Package id 0\n",
            "sys/class/hwmon/hwmon0/temp2_input": "48500\n",
            "proc/mounts": "/dev/sda1 / ext4 rw 0 0\n"
            "/dev/sda1 /var/lib/docker ext4 rw 0 0\n"  # a bind mount of the same disk
            "/dev/sdb1 /mnt/my\\040disk xfs rw 0 0\n"
            "server:/share /mnt/nfs nfs4 rw 0 0\n"
            "//nas/share /mnt/smb cifs rw 0 0\n"
            "tmpfs /run tmpfs rw 0 0\n"
            "/dev/loop0 /snap/core squashfs ro 0 0\n"
            "overlay /var/lib/docker/overlay2/x/merged overlay rw 0 0\n",
        },
    )


def test_the_numbers_are_exact(root, monkeypatch):
    asked = []
    monkeypatch.setattr(
        program.os, "statvfs", lambda p: asked.append(p) or Vfs(1000, 250, 4096), raising=False
    )
    before = program.counters(str(root))
    write(root, {"proc/stat": STAT_LATER, "proc/net/dev": NET.replace("1000 0", "7000 0")})
    after = program.counters(str(root))
    out = program.report(before, after, 60, str(root))
    assert out["version"] == 1 and out["program"] == "1"
    # processor: 1000 ticks went by, 800 of them idle (idle plus iowait)
    assert out["cpu"] == 20.0 and out["cores"] == 2
    assert out["net"] == [100.0, 0.0]  # eth0 only: 6000 bytes in 60 seconds
    assert out["io"] == [0.0, 0.0]
    assert out["memory"] == [2000 * 1024, 8000 * 1024]
    assert out["swap"] == [500 * 1024, 2000 * 1024]
    assert out["load"] == [0.5, 0.4, 0.3]
    assert out["uptime"] == 3600.5 and out["kernel"] == "6.1.0-28-amd64"
    assert out["os"] == "Debian GNU/Linux 12 (bookworm)"
    assert out["temperatures"] == [
        {"name": "coretemp Package id 0", "c": 51.0},
        {"name": "coretemp temp2", "c": 48.5},
    ]
    assert out["disks"] == [
        {"mount": "/", "used": 750 * 4096, "total": 1000 * 4096},
        {"mount": "/mnt/my disk", "used": 750 * 4096, "total": 1000 * 4096},
    ]
    # network shares, memory and image file systems are never asked (Review Focus 5)
    assert {Path(p).name for p in asked} == {root.name, "my disk"}


def test_disk_bytes_count_whole_disks_only(root):
    counted = program.counters(str(root))
    assert (counted["read"], counted["written"]) == (100 * 512, 200 * 512)
    assert (counted["rx"], counted["tx"]) == (1000, 2000)


def test_whatever_cannot_be_read_is_null(tmp_path):
    write(tmp_path, {"proc/meminfo": "MemTotal: 8000 kB\n"})
    empty = program.counters(str(tmp_path))
    out = program.report(empty, empty, 60, str(tmp_path))
    assert out["cpu"] is None and out["net"] == [None, None] and out["io"] == [None, None]
    assert out["memory"] == [None, 8000 * 1024] and out["swap"] == [None, None]
    assert out["load"] == [None, None, None] and out["cores"] is None and out["uptime"] is None
    assert out["temperatures"] == [] and out["disks"] == [] and out["os"] is None


def test_a_counter_that_went_back_is_unknown():
    moved = program.rates({"rx": 500, "cpu": (10, 5)}, {"rx": 100, "cpu": (10, 5)}, 60)
    assert moved["rx"] is None and moved["cpu"] is None


def test_a_hanging_mount_never_stops_the_report(root, monkeypatch):
    release = threading.Event()

    def statvfs(path):
        if path.endswith("my disk"):
            release.wait(10)  # a dead network drive
        return Vfs(10, 5, 4096)

    monkeypatch.setattr(program.os, "statvfs", statvfs, raising=False)
    started = time.monotonic()
    first = program.disks(str(root), seconds=0.2)
    second = program.disks(str(root), seconds=0.2)  # still hanging: not asked again
    assert time.monotonic() - started < 1.5
    assert [d["mount"] for d in first] == ["/"] == [d["mount"] for d in second]
    release.set()
    time.sleep(0.1)
    assert [d["mount"] for d in program.disks(str(root), seconds=0.2)] == ["/", "/mnt/my disk"]


def test_a_full_disk_does_not_matter_the_program_writes_nothing(root, monkeypatch):
    real = builtins.open

    def read_only(file, mode="r", *args, **kwargs):
        if set(mode) & set("wax+"):
            raise OSError(28, "No space left on device")
        return real(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", read_only)
    monkeypatch.setattr(program.os, "statvfs", lambda p: Vfs(10, 0, 4096), raising=False)
    out = program.report(program.counters(str(root)), program.counters(str(root)), 60, str(root))
    assert out["disks"][0]["used"] == out["disks"][0]["total"]


@pytest.mark.parametrize(
    ("address", "ok"),
    [
        ("https://omni.example.com", True),
        ("https://omni.example.com:8443/", True),
        ("http://127.0.0.1:8080", True),
        ("http://192.168.1.5", True),
        ("http://localhost:9998", True),
        ("http://omni.example.com", False),
        ("ftp://omni.example.com", False),
        ("omni.example.com", False),
    ],
)
def test_plain_http_only_for_a_local_address(address, ok):
    if ok:
        assert program.target(address).endswith("/server/report")
    else:
        with pytest.raises(ValueError):
            program.target(address)


def test_a_redirect_is_never_followed_and_the_key_goes_only_in_the_header():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302 if self.path == "/server/report" else 200)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        opener = program.urllib.request.build_opener(program._NoRedirect)
        url = program.target(f"http://127.0.0.1:{server.server_port}")
        status, _ = program.send(url, KEY, {"version": 1}, opener)
    finally:
        server.shutdown()
        server.server_close()
    assert status == 302
    assert seen == [("/server/report", f"Bearer {KEY}")]


def test_an_odd_answer_from_a_proxy_does_not_end_the_program():
    import socket

    listener = socket.create_server(("127.0.0.1", 0))

    def garbage():
        conn, _ = listener.accept()
        conn.recv(65536)
        conn.sendall(b"HELLO THERE\r\n\r\n")
        conn.close()

    threading.Thread(target=garbage, daemon=True).start()
    try:
        opener = program.urllib.request.build_opener(program._NoRedirect)
        url = program.target(f"http://127.0.0.1:{listener.getsockname()[1]}")
        status, why = program.send(url, KEY, {"version": 1}, opener)
    finally:
        listener.close()
    assert status is None and why


def test_ctrl_c_ends_the_installer():
    script = (PROGRAM / "install.sh").read_text(encoding="utf-8")
    traps = [line.strip() for line in script.splitlines() if line.strip().startswith("trap ")]
    for line in traps:  # INT and TERM only ever exit, so the EXIT cleanup runs and nothing goes on
        assert ("INT" not in line and "TERM" not in line) or line.startswith(
            "trap 'exit 130' INT TERM"
        )
    sh = shutil.which("sh")
    if sh is None:
        return
    lines = "\n".join(["TMP=$(mktemp)", *traps, "kill -INT $$", "echo still running"])
    done = subprocess.run(
        [sh, "-c", lines], check=False, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 130 and "still running" not in done.stdout


def test_the_program_runs_on_python_3_6():
    ast.parse(SOURCE.read_text(encoding="utf-8"), feature_version=(3, 6))
    assert b"\r" not in SOURCE.read_bytes()


def test_the_program_refuses_a_bad_key_file(tmp_path, capsys):
    (tmp_path / "key").write_text("not a key\n")
    assert program.main(["x", "https://omni.example.com", str(tmp_path / "key")]) == 2
    assert "key file" in capsys.readouterr().out


# Served by the hub


def test_the_hub_serves_the_program_and_the_installer_with_its_address(hub):
    hub.cookies.clear()  # nobody signed in: the server has no account
    assert hub.get("/server/install.sh").status_code == 409  # no saved address yet
    served = hub.get("/server/omnikrux-server.py")
    assert served.status_code == 200 and served.text == SOURCE.read_text(encoding="utf-8")
    from tests.hub.conftest import sign_in

    sign_in(hub)
    hub.put("/api/hub/address", json={"address": "https://omni.example.com"})
    hub.cookies.clear()
    script = hub.get("/server/install.sh")
    assert script.status_code == 200 and script.headers["cache-control"] == "no-store"
    assert "ADDRESS=https://omni.example.com\n" in script.text
    assert "__OMNIKRUX_ADDRESS__" not in script.text and KEY not in script.text
    assert b"\r" not in (PROGRAM / "install.sh").read_bytes()


@pytest.mark.parametrize(
    "address",
    ["https://a.example.com'; rm -rf /; '", "https://a.example.com/$(id)", "https://%n.example"],
)
def test_an_odd_saved_address_never_reaches_the_script(hub, address):
    from omnikrux.hub.address import save_address

    hub.run(save_address(hub.app.state.sessionmaker, address))  # past the checks in Settings
    hub.cookies.clear()
    assert hub.get("/server/install.sh").status_code == 409


def test_a_public_plain_http_address_gets_no_installer(hub):
    from omnikrux.hub.address import save_address

    hub.run(save_address(hub.app.state.sessionmaker, "http://omni.example.com"))
    hub.cookies.clear()
    refused = hub.get("/server/install.sh")
    assert refused.status_code == 409 and "https" in refused.text
    hub.run(save_address(hub.app.state.sessionmaker, "http://192.168.1.5:9998"))
    assert hub.get("/server/install.sh").status_code == 200


def test_running_the_installer_again_asks_for_a_new_key_and_enter_keeps_the_old():
    script = (PROGRAM / "install.sh").read_text(encoding="utf-8")
    assert "press Enter to keep the one it has" in script
    assert "KEEP=1" in script.split("press Enter to keep")[1]  # kept only after asking


def test_the_unit_is_hardened_and_runs_as_its_own_user():
    script = (PROGRAM / "install.sh").read_text(encoding="utf-8")
    for line in (
        "User=$USER_NAME",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=read-only",
        "PrivateTmp=yes",
        "CapabilityBoundingSet=\n",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
        "MemoryMax=64M",
        "Restart=always",
        "RestartSec=30",
    ):
        assert line in script
    assert "OMNIKRUX_KEY" in script and "stty -echo" in script and "--max-redirs 0" in script
    assert "text=True" not in SOURCE.read_text(encoding="utf-8")  # Python 3.6 has no text=


def test_the_installer_warns_about_plain_http():
    script = (PROGRAM / "install.sh").read_text(encoding="utf-8")
    assert 'http://*) echo "Warning:' in script and "someone on the same network" in script
