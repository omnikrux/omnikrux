"""install.sh and install.ps1, run with a fake docker: the keys they write, what they keep on a
second run and what they refuse before anything starts."""

import os
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from omnikrux.config import JOIN_KEY_APPS

REPO = Path(__file__).resolve().parents[2]
# `ps -q` answers "a hub of this project runs" when FAKE_HUB is set; `ps -aq` finds one left
# over when FAKE_LEFTOVER is set. Every call is logged.
SH_DOCKER = """#!/bin/sh
echo "$*" >>"$DOCKER_LOG"
case "$1 $2" in
  "ps -q") [ -z "$FAKE_HUB" ] || echo abc ;;
  "ps -aq") [ -z "$FAKE_LEFTOVER" ] || echo abc ;;
  "ps -a") for app in $FAKE_APPS; do echo "omnikrux-$app-1"; done ;;
  "info ") [ -z "$FAKE_DOWN" ] || exit 1 ;;
esac
"""
CMD_DOCKER = """@echo off\r
echo %*>>"%DOCKER_LOG%"\r
if "%1 %2"=="ps -q" if defined FAKE_HUB echo abc\r
if "%1 %2"=="ps -aq" if defined FAKE_LEFTOVER echo abc\r
if "%1 %2"=="ps -a" for %%a in (%FAKE_APPS%) do echo omnikrux-%%a-1\r
if "%1"=="info" if defined FAKE_DOWN exit /b 1\r
exit /b 0\r
"""


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def hub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture(params=["sh", "ps1"])
def install(request, tmp_path, hub):
    """run(*apps, **env) runs one of the scripts in tmp_path/work."""
    kind = request.param
    program = shutil.which("sh" if kind == "sh" else "powershell")
    if program is None or (kind == "ps1" and sys.platform != "win32"):
        pytest.skip(f"no {kind} here")
    bin_dir, work, home = tmp_path / "bin", tmp_path / "work", tmp_path / "home"
    for folder in (bin_dir, work / "omnikrux", home):
        folder.mkdir(parents=True)
    (work / "omnikrux" / "docker-compose.yml").write_text("services: {}\n")  # no download
    fake = bin_dir / ("docker" if kind == "sh" else "docker.cmd")
    fake.write_bytes((SH_DOCKER if kind == "sh" else CMD_DOCKER).encode())
    fake.chmod(0o755)
    log = tmp_path / "docker.log"
    base = {k: v for k, v in os.environ.items() if not k.startswith(("OMNIKRUX_", "COMPOSE_"))}
    base |= {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "USERPROFILE": str(home),
        "DOCKER_LOG": str(log),
        "OMNIKRUX_PORT": str(hub),
    }

    def run(*apps, running=True, **env):
        command = (
            [program, str(REPO / "install.sh"), *apps]
            if kind == "sh"
            else [program, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
            + [str(REPO / "install.ps1"), *apps]
        )
        log.write_text("")
        done = subprocess.run(
            command,
            cwd=work,
            env={**base, "FAKE_HUB": "1" if running else "", **env},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        ups = [line for line in log.read_text().splitlines() if " up -d" in line]
        return done, ups

    run.env_file = work / "omnikrux" / ".env"
    run.port = hub
    run.kind = kind
    return run


def read_env(path: Path) -> dict[str, str]:
    lines = [line for line in path.read_text().splitlines() if line]
    assert all("=" in line for line in lines), lines
    return dict(line.split("=", 1) for line in lines)


def test_first_run_makes_every_key_and_starts_kubernetes(install):
    done, ups = install()
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile kubernetes up -d --build"]
    env = read_env(install.env_file)
    keys = [v for k, v in env.items() if k.startswith("OMNIKRUX_JOIN_KEY_")]
    assert {
        f"OMNIKRUX_JOIN_KEY_{a.upper()}" for a in (*JOIN_KEY_APPS, "compliance", "agents")
    } <= set(env)
    assert all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys)
    assert len(set(keys)) == len(keys) == 9
    assert env["OMNIKRUX_SOURCE"] == "https://github.com/omnikrux/omnikrux.git#main"
    assert env["OMNIKRUX_PORT"] == str(install.port)
    assert f"http://localhost:{install.port}" in done.stdout
    assert "Setup code" in done.stdout
    assert not keys[0] in done.stdout + done.stderr


def test_without_the_kubernetes_app_nothing_asks_for_a_kubeconfig(install):
    done, ups = install("monitoring", "calendar")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "kubeconfig" not in (done.stdout + done.stderr).lower()
    assert ups == ["compose --profile monitoring --profile calendar up -d --build"]


def test_with_the_kubernetes_app_a_missing_kubeconfig_is_said(install):
    for apps in ((), ("kubernetes", "monitoring"), ("all",)):
        done, _ = install(*apps)
        assert "No kubeconfig" in done.stdout, apps


def test_a_second_run_keeps_every_line_and_adds_apps(install):
    # An old file with a key of the person's own, no new line at the end.
    install.env_file.write_bytes(b"OMNIKRUX_JOIN_KEY_EMAIL=" + b"e" * 40)
    done, ups = install("monitoring", "calendar")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile monitoring --profile calendar up -d --build"]
    first = install.env_file.read_bytes()
    assert read_env(install.env_file)["OMNIKRUX_JOIN_KEY_EMAIL"] == "e" * 40
    done, ups = install("all")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile all up -d --build"]
    assert install.env_file.read_bytes() == first
    # The apps already there are updated with the rest, and nothing is added.
    done, ups = install(FAKE_APPS="hub email monitoring")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile email --profile monitoring up -d --build"]


def test_a_key_written_with_export_is_kept(install):
    line = b"export OMNIKRUX_JOIN_KEY_EMAIL=" + b"e" * 40 + b"\n"
    install.env_file.write_bytes(line)
    done, _ = install()
    assert done.returncode == 0, done.stdout + done.stderr
    assert install.env_file.read_text().count("OMNIKRUX_JOIN_KEY_EMAIL") == 1


def test_nobody_else_can_read_the_keys(install):
    if install.kind == "sh" and sys.platform == "win32":
        pytest.skip("chmod sets no Windows rights; Windows uses install.ps1")
    # A file that was open to everyone before.
    install.env_file.write_text("")
    if sys.platform == "win32":
        subprocess.run(["icacls", str(install.env_file), "/grant", "*S-1-5-32-545:R"], check=True)
    else:
        install.env_file.chmod(0o644)
    done, _ = install()
    assert done.returncode == 0, done.stdout + done.stderr
    if sys.platform != "win32":
        assert install.env_file.stat().st_mode & 0o777 == 0o600
        return
    listed = subprocess.run(
        ["icacls", str(install.env_file)], capture_output=True, text=True, check=True
    ).stdout
    # One entry, and it names a user, not a group such as BUILTIN\Users.
    entries = [line for line in listed.splitlines() if ":(" in line]
    assert len(entries) == 1 and "BUILTIN" not in entries[0], listed


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX rights")
def test_a_folder_others_can_write_to_is_refused(install):
    install.env_file.parent.chmod(0o777)
    done, ups = install()
    assert done.returncode != 0 and ups == [] and "folder of your own" in done.stderr


def test_a_folder_that_stays_open_to_others_is_refused(install):
    if install.kind != "ps1":
        pytest.skip("Windows rights")
    # An entry of its own for another group survives the lock.
    folder = str(install.env_file.parent)
    subprocess.run(["icacls", folder, "/grant", "*S-1-5-32-545:(OI)(CI)M"], check=True)
    done, ups = install()
    assert done.returncode != 0 and ups == [] and "Other accounts have rights" in done.stdout
    assert not install.env_file.exists()


def test_ready_images_are_not_built(install):
    done, ups = install(OMNIKRUX_IMAGES="ghcr.io/omnikrux/omnikrux")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile kubernetes up -d"]


@pytest.mark.parametrize(
    "apps, env, says",
    [
        (["nothing"], {}, "Unknown app"),
        ([], {"running": False}, "is taken"),  # something else answers on the port
        ([], {"FAKE_LEFTOVER": "1"}, "from another folder"),
        ([], {"FAKE_DOWN": "1"}, "not running"),
        ([], {"COMPOSE_FILE": "other.yml"}, "COMPOSE_FILE"),
    ],
)
def test_refused_before_anything_starts(install, apps, env, says):
    done, ups = install(*apps, **env)
    assert done.returncode != 0
    assert says in done.stdout + done.stderr
    assert ups == [] and not install.env_file.exists()


def test_refused_inside_an_omnikrux_folder(install):
    (install.env_file.parent.parent / "docker-compose.yml").write_text("# OMNIKRUX_JOIN_KEY\n")
    done, ups = install()
    assert done.returncode != 0 and ups == [] and "folder above" in done.stdout + done.stderr


@pytest.mark.parametrize("ref, says", [("other", "follows"), ("../x", "Bad OMNIKRUX_REF")])
def test_a_ref_that_cannot_be_installed_is_refused(install, ref, says):
    if ref == "other":
        install.env_file.write_text("OMNIKRUX_SOURCE=https://example.invalid/r.git#main\n")
    done, ups = install(OMNIKRUX_REF=ref)
    assert done.returncode != 0 and ups == []
    assert says in done.stdout + done.stderr


def test_the_scripts_know_every_app_of_the_compose_file():
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text("utf-8"))["services"]
    apps = set(services) - {"hub", "migrate", "agents-shell"}
    sh = re.search(r'^APPS="([^"]+)"', (REPO / "install.sh").read_text("utf-8"), re.MULTILINE)[1]
    ps = re.search(r"\$apps = (.+)", (REPO / "install.ps1").read_text("utf-8"))[1]
    assert set(sh.split()) == set(re.findall(r"'([a-z-]+)'", ps)) == apps
    for name, service in services.items():
        assert service["build"]["context"] == "${OMNIKRUX_SOURCE:-.}", name


@pytest.mark.parametrize("alias, host", [("", "127.0.0.1"), ("inet 127.0.0.2 netmask", None)])
def test_on_macos_port_forwards_move_only_without_the_second_loopback(tmp_path, hub, alias, host):
    program = shutil.which("sh")
    if program is None:
        pytest.skip("no sh here")
    bin_dir, work = tmp_path / "bin", tmp_path / "work"
    (work / "omnikrux").mkdir(parents=True)
    bin_dir.mkdir()
    (work / "omnikrux" / "docker-compose.yml").write_text("services: {}\n")
    for name, body in (
        ("docker", SH_DOCKER),
        ("uname", "#!/bin/sh\necho Darwin\n"),
        ("ifconfig", f"#!/bin/sh\necho '{alias}'\n"),
    ):
        (bin_dir / name).write_bytes(body.encode())
        (bin_dir / name).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OMNIKRUX_", "COMPOSE_"))}
    env |= {
        "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
        "HOME": str(tmp_path),
        "DOCKER_LOG": str(tmp_path / "docker.log"),
        "OMNIKRUX_PORT": str(hub),
        "FAKE_HUB": "1",
    }
    done = subprocess.run(
        [program, str(REPO / "install.sh")],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert read_env(work / "omnikrux" / ".env").get("OMNIKRUX_PORT_FORWARD_HOST") == host
    assert ("other containers on this Mac" in done.stdout) == (host is not None)


def test_the_sample_cluster_only_when_asked_and_it_brings_kubernetes(install):
    if install.kind == "ps1":
        pytest.skip("install.sh only")
    ran = install.env_file.parent / "ran"
    (install.env_file.parent / "sample-cluster.sh").write_bytes(b"echo >>ran\n")
    done, _ = install("monitoring")
    assert done.returncode == 0 and not ran.exists(), done.stdout + done.stderr
    done, ups = install("--sample", "monitoring")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile monitoring --profile kubernetes up -d --build"]
    assert ran.exists()
