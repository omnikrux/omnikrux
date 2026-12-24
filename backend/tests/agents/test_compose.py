"""The `agents` compose profile: the shell gets nothing of OmniKrux's (X155)."""

import json
import os
import shutil
import subprocess

import pytest

from tests.test_deploy_hardening import KEYS, REPO, stage

KEY = "n" * 40


def services(*profiles: str) -> dict:
    if shutil.which("docker") is None:
        pytest.skip("Docker isn't installed")
    env = {**os.environ, **KEYS, "OMNIKRUX_JOIN_KEY_AGENTS": KEY}
    args = [arg for p in profiles for arg in ("--profile", p)]
    try:
        done = subprocess.run(
            ["docker", "compose", "-f", str(REPO / "docker-compose.yml"), *args]
            + ["config", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("docker compose isn't available")
    if done.returncode != 0 and "unknown" in done.stderr.lower():
        pytest.skip("docker compose isn't available")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.compose
def test_the_agents_profile_is_off_unless_asked_for():
    assert not {"agents", "agents-shell"} & set(services("all")["services"])


@pytest.mark.compose
def test_the_shell_has_no_key_no_socket_no_host_files_and_one_way_out():
    config = services("all", "agents")
    found = config["services"]
    shell, agents = found["agents-shell"], found["agents"]
    for name, service in (("agents", agents), ("agents-shell", shell)):
        assert service["user"] == "10001:10001", name
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
    env = shell.get("environment", {})
    assert not any("JOIN_KEY" in name or KEY in str(value) for name, value in env.items())
    assert agents["environment"]["OMNIKRUX_JOIN_KEY"] == KEY
    mounts = [(m["type"], m.get("source"), m["target"]) for m in shell.get("volumes", [])]
    assert mounts == [("volume", "agents-home", "/home")]
    assert not any("docker.sock" in str(m) for s in found.values() for m in s.get("volumes", []))
    assert int(shell["mem_limit"]) == 4 * 1024**3
    assert float(shell["cpus"]) == 2 and shell["pids_limit"] == 512

    networks = {name: set(service.get("networks", {})) for name, service in found.items()}
    assert networks["agents-shell"] == {"agents-shell", "agents-out"}
    assert networks["agents"] == {"agents", "agents-shell"}
    assert config["networks"]["agents-shell"]["internal"] is True
    # Only the hub (for MCP) and the agents app are ever next to the shell.
    neighbours = {n for n, nets in networks.items() if nets & networks["agents-shell"]}
    assert neighbours == {"agents-shell", "agents", "hub"}
    assert "agents-shell" not in networks["hub"]


def test_the_shell_image_holds_no_omnikrux_code_but_its_server():
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    start = text.index("\nFROM ${PYTHON_IMAGE} AS agents-shell\n")
    end = text.find("\nFROM ", start + 1)
    shell = text[start : end if end != -1 else len(text)]
    copies = [line for line in shell.splitlines() if line.startswith("COPY")]
    files = "server.py backend/omnikrux/agents/home.py backend/omnikrux/agents/bashrc"
    assert copies == [
        "COPY --from=pip-wheel /out/ /tmp/pip/",
        "COPY licenses/ /usr/share/licenses/omnikrux/",
        f"COPY backend/omnikrux/agents/{files} /opt/agents/",
        "COPY --chmod=755 backend/omnikrux/agents/apk /opt/agents/bin/apk",
    ]
    assert "JOIN_KEY" not in shell
    assert "USER 10001:10001" in shell
    assert "JOIN_KEY" not in stage("agents")


def test_the_app_image_holds_the_text_it_serves():
    # app.py imports home.py for the instructions text, so the image must carry it.
    assert "agents/home.py" not in stage("agents")
