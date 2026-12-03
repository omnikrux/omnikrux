"""The images, the compose file and the Helm chart run every container as uid 10001, with a
read-only root filesystem (only /data and /tmp writable) and no Linux capabilities."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "deploy" / "helm" / "omnikrux"
IMAGES = ("hub", "kubernetes", "monitoring", "email", "calendar")


def stage(name: str) -> str:
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    start = text.index(f"\nFROM python AS {name}\n")
    end = text.find("\nFROM ", start + 1)
    return text[start : end if end != -1 else len(text)]


def test_every_image_runs_as_10001_with_a_healthcheck():
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    base = text[text.index(" AS python\n") : text.index("\nFROM python AS ")]
    assert "addgroup -g 10001" in base and "adduser -u 10001" in base
    assert 'ENTRYPOINT ["/sbin/tini", "--"]' in base
    assert "/uv" not in base and "uv sync" not in base  # uv and its cache stay in the deps stage
    for name in IMAGES:
        body = stage(name)
        assert "USER 10001:10001" in body, name
        assert "HEALTHCHECK" in body and "CMD [" in body, name
        assert "uv " not in body, name
        assert "compileall" in body, name  # no runtime writes, so bytecode is built in
    assert re.search(r"astral-sh/uv:[0-9.]+@sha256:[0-9a-f]{64} ", text)
    # Every runtime base is Alpine, pinned by tag and digest.
    for arg in ("PYTHON_IMAGE", "ALPINE_IMAGE", "NODE_IMAGE"):
        value = re.search(rf"^ARG {arg}=(\S+)$", text, re.MULTILINE)[1]
        assert re.fullmatch(r"[a-z]+:[0-9.]+(-alpine)?[0-9.]*@sha256:[0-9a-f]{64}", value), value
        assert "alpine" in value


def test_build_context_is_an_allow_list():
    lines = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules[0] == "*"
    assert "**/.env*" in rules


def _containers(docs: list[dict]) -> list[tuple[dict, dict]]:
    out = []
    for doc in docs:
        if doc and doc.get("kind") == "Deployment":
            pod = doc["spec"]["template"]["spec"]
            out += [(pod, c) for c in pod["containers"]]
    return out


def check_rendered_chart(docs: list[dict]) -> None:
    containers = _containers(docs)
    assert len(containers) == len(IMAGES)
    for pod, container in containers:
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
        security = container["securityContext"]
        assert security["readOnlyRootFilesystem"] is True
        assert security["allowPrivilegeEscalation"] is False
        assert security["capabilities"] == {"drop": ["ALL"]}
        mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
        assert "/tmp" in mounts
        volumes = {v["name"]: v for v in pod["volumes"]}
        assert "emptyDir" in volumes[mounts["/tmp"]]


@pytest.mark.helm
def test_helm_chart_hardens_every_container():
    tools = REPO / ".tools"
    helm = next((p for p in (tools / "helm", tools / "helm.exe") if p.is_file()), None)
    if helm is None:
        pytest.skip("needs Helm in .tools/ (scripts/dev-monitoring-tools.sh)")
    done = subprocess.run(
        [str(helm), "template", "x", str(CHART), "--set", "email.enabled=true"]
        + ["--set", "calendar.enabled=true", "--set", "joinKey=k"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    check_rendered_chart(list(yaml.safe_load_all(done.stdout)))


@pytest.mark.compose
def test_compose_hardens_every_service():
    if shutil.which("docker") is None:
        pytest.skip("Docker isn't installed")
    env = {**os.environ, "OMNIKRUX_JOIN_KEY": "k"}
    try:
        done = subprocess.run(
            ["docker", "compose", "-f", str(REPO / "docker-compose.yml")]
            + ["--profile", "all", "--profile", "migrate", "config", "--format", "json"],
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
    services = json.loads(done.stdout)["services"]
    assert set(services) == {*IMAGES, "migrate"}
    for name, service in services.items():
        assert service["user"] == "10001:10001", name
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        assert "/tmp" in service["tmpfs"], name
