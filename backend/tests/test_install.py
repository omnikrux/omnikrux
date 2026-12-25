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
esac
"""
CMD_DOCKER = """@echo off\r
echo %*>>"%DOCKER_LOG%"\r
if "%1 %2"=="ps -q" if defined FAKE_HUB echo abc\r
if "%1 %2"=="ps -aq" if defined FAKE_LEFTOVER echo abc\r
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
    assert {f"OMNIKRUX_JOIN_KEY_{a.upper()}" for a in (*JOIN_KEY_APPS, "compliance", "agents")} <= set(
        env
    )
    assert all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys)
    assert len(set(keys)) == len(keys) == 9
    assert env["OMNIKRUX_SOURCE"] == "https://github.com/omnikrux/omnikrux.git#main"
    assert env["OMNIKRUX_PORT"] == str(install.port)
    assert f"http://localhost:{install.port}" in done.stdout
    assert "Setup code" in done.stdout
    assert not keys[0] in done.stdout + done.stderr


def test_a_second_run_keeps_every_line_and_adds_apps(install):
    # An old file with a key of the person's own, no new line at the end.
    install.env_file.write_bytes(b"OMNIKRUX_JOIN_KEY_EMAIL=" + b"e" * 40)
    done, ups = install("monitoring", "calendar")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile monitoring --profile calendar up -d --build"]
    first = install.env_file.read_bytes()
    assert read_env(install.env_file)["OMNIKRUX_JOIN_KEY_EMAIL"] == "e" * 40
    done, ups = install("all", OMNIKRUX_REF="other")
    assert done.returncode == 0, done.stdout + done.stderr
    assert ups == ["compose --profile all up -d --build"]
    assert install.env_file.read_bytes() == first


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
    ],
)
def test_refused_before_anything_starts(install, apps, env, says):
    done, ups = install(*apps, **env)
    assert done.returncode != 0
    assert says in done.stdout + done.stderr
    assert ups == [] and not install.env_file.exists()


def test_the_scripts_know_every_app_of_the_compose_file():
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text("utf-8"))["services"]
    apps = set(services) - {"hub", "migrate", "agents-shell"}
    sh = re.search(r'^APPS="([^"]+)"', (REPO / "install.sh").read_text("utf-8"), re.MULTILINE)[1]
    ps = re.search(r"\$apps = (.+)", (REPO / "install.ps1").read_text("utf-8"))[1]
    assert set(sh.split()) == set(re.findall(r"'([a-z-]+)'", ps)) == apps
    for name, service in services.items():
        assert service["build"]["context"] == "${OMNIKRUX_SOURCE:-.}", name
