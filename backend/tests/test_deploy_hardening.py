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
IMAGES = (
    "hub",
    "kubernetes",
    "monitoring",
    "email",
    "calendar",
    "infra",
    "compliance",
    "secops",
    "assistant",
)
APPS = IMAGES[1:]
# Each app's own join key (OMNIKRUX_JOIN_KEY_<APP>), for rendering.
KEYS = {f"OMNIKRUX_JOIN_KEY_{app.upper()}": app[0] * 40 for app in APPS}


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
        # CA-165: a wedged process is restarted, not only taken out of the Service.
        assert container["livenessProbe"]["failureThreshold"] >= 3, container["name"]
        assert container["readinessProbe"]["exec"], container["name"]
        # Review: a long migration at start is never killed by liveness halfway.
        assert container["startupProbe"]["failureThreshold"] >= 60, container["name"]
        if container["name"] == "kubernetes":  # CA-40: 8 s for streams, then up to 30 s cleanup
            assert pod["terminationGracePeriodSeconds"] >= 40


def check_keys_and_policies(docs: list[dict]) -> None:
    """SA-3, SA-5, SA-23: no service account token, one join key per app, and NetworkPolicies
    that keep the hub's web port closed and the apps reachable from the hub only."""
    secret_keys = {f"join-key-{app}" for app in APPS}
    for doc in docs:
        if doc and doc.get("kind") == "Deployment":
            pod = doc["spec"]["template"]["spec"]
            assert pod["automountServiceAccountToken"] is False, doc["metadata"]["name"]
            [container] = pod["containers"]
            env = {
                e["name"]: e["valueFrom"]["secretKeyRef"]["key"]
                for e in container["env"]
                if "valueFrom" in e
            }
            if container["name"] == "hub":
                assert env == {
                    f"OMNIKRUX_JOIN_KEY_{app.upper()}": f"join-key-{app}" for app in APPS
                }
            else:
                assert env == {"OMNIKRUX_JOIN_KEY": f"join-key-{container['name']}"}
    [secret] = [d for d in docs if d and d["kind"] == "Secret"]
    assert secret_keys <= set(secret["data"]) and len(
        {secret["data"][k] for k in secret_keys}
    ) == len(secret_keys)
    policies = {
        d["metadata"]["name"]: d["spec"] for d in docs if d and d["kind"] == "NetworkPolicy"
    }
    hub, apps = policies["x-omnikrux-hub"], policies["x-omnikrux-apps"]
    assert hub["podSelector"]["matchLabels"]["omnikrux/component"] == "hub"
    [rule] = hub["ingress"]  # the internal port, from the apps only: 8080 is open to no one
    assert rule["ports"] == [{"port": 8081}] and rule["from"][0]["podSelector"]
    [rule] = apps["ingress"]
    app_ports = {c["ports"][0]["containerPort"] for _, c in _containers(docs) if c["name"] != "hub"}
    assert len(app_ports) == len(APPS)
    assert {p["port"] for p in rule["ports"]} == app_ports
    assert rule["from"] == [
        {
            "podSelector": {
                "matchLabels": {"app.kubernetes.io/instance": "x", "omnikrux/component": "hub"}
            }
        }
    ]
    assert apps["policyTypes"] == ["Ingress", "Egress"]
    egress = apps["egress"]
    assert {"port": 8081, "protocol": "TCP"} in egress[0]["ports"]
    assert egress[1]["to"] == [{"namespaceSelector": {}}] and "ports" not in egress[1]
    assert "169.254.0.0/16" in egress[2]["to"][0]["ipBlock"]["except"]


def helm_template(*sets: str, chart: Path = CHART) -> subprocess.CompletedProcess:
    tools = REPO / ".tools"
    helm = next((p for p in (tools / "helm", tools / "helm.exe") if p.is_file()), None)
    if helm is None:
        pytest.skip("needs Helm in .tools/ (scripts/dev-monitoring-tools.sh)")
    args = [arg for value in sets for arg in ("--set", value)]
    return subprocess.run(
        [str(helm), "template", "x", str(chart), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.mark.helm
def test_helm_chart_hardens_every_container():
    done = helm_template(*(f"{app}.enabled=true" for app in APPS), "joinKey=" + "k" * 40)
    assert done.returncode == 0, done.stderr
    docs = list(yaml.safe_load_all(done.stdout))
    check_rendered_chart(docs)
    check_keys_and_policies(docs)


@pytest.mark.helm
def test_helm_refuses_a_short_join_key():
    done = helm_template("joinKey=short")
    assert done.returncode != 0 and "at least 32 characters" in done.stderr


@pytest.mark.helm
def test_helm_without_a_cluster_needs_a_join_key():
    """CA-42: `helm template` and Argo CD can't read the old Secret, so a new key per render
    would split the hub from its apps; a set joinKey renders the same Secret every time."""
    done = helm_template()
    assert done.returncode != 0 and "set joinKey or existingJoinKeySecret" in done.stderr
    first, second = (helm_template("joinKey=" + "k" * 40) for _ in range(2))
    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert helm_template("existingJoinKeySecret=mine").returncode == 0


@pytest.mark.compose
def test_compose_hardens_every_service():
    if shutil.which("docker") is None:
        pytest.skip("Docker isn't installed")
    env = {**os.environ, **KEYS}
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
    for name in ("infra", "compliance", "secops"):
        # S-17: the name points at the container itself, not the host's loopback
        assert services[name]["extra_hosts"] == ["host.docker.internal=127.0.0.1"], name
    # X101: a person types a server address in these three, so they reach the host like the hub;
    # the forwards on 127.0.0.2 stay out of reach (checked on Docker Desktop).
    for name in ("hub", "kubernetes", "monitoring", "email", "calendar", "assistant"):
        assert services[name]["extra_hosts"] == ["host.docker.internal=host-gateway"], name
    assert services["kubernetes"]["stop_grace_period"] in ("40s", 40, "40")  # CA-40
    # S-17: Docker Desktop's gateway (192.168.65.254) reaches only the host's 127.0.0.1, so the
    # forwards are published on 127.0.0.2 and shown there.
    assert {p["host_ip"] for p in services["kubernetes"]["ports"]} == {"127.0.0.2"}
    assert services["kubernetes"]["environment"]["OMNIKRUX_PORT_FORWARD_HOST"] == "127.0.0.2"
    # SA-5: each app gets only its own key; the hub gets every key.
    for app in APPS:
        assert services[app]["environment"]["OMNIKRUX_JOIN_KEY"] == app[0] * 40, app
        assert not any(
            name.startswith("OMNIKRUX_JOIN_KEY_") for name in services[app]["environment"]
        )
    assert {k: services["hub"]["environment"][k] for k in KEYS} == KEYS
    # SA-12: only the hub shares a network with Kubernetes (its port-forwards listen there).
    networks = {name: set(service.get("networks", {})) for name, service in services.items()}
    assert not networks["kubernetes"] & (networks["email"] | networks["calendar"])
    for app in APPS:
        assert networks[app] <= networks["hub"], app
        others = set(APPS) - {app}
        assert all(not networks[app] & networks[other] for other in others), app


@pytest.mark.helm
@pytest.mark.parametrize("gone", APPS)
def test_an_existing_join_key_secret_must_hold_every_app(tmp_path, gone):
    # `helm template` has no cluster to look up, so a copy of the chart reads the Secret from values.
    chart = shutil.copytree(CHART, tmp_path / "chart")
    secret = chart / "templates" / "secret.yaml"
    lookup = 'lookup "v1" "Secret" .Release.Namespace $name'
    text = secret.read_text(encoding="utf-8")
    assert lookup in text
    secret.write_text(text.replace(lookup, ".Values.found"), encoding="utf-8")
    found = [f"found.data.join-key-{app}=x" for app in APPS if app != gone]
    result = helm_template("existingJoinKeySecret=mine", *found, chart=chart)
    assert result.returncode != 0 and f"has no join-key-{gone}:" in result.stderr


def test_scan_covers_every_image():
    text = (REPO / "scripts" / "scan.sh").read_text(encoding="utf-8")
    loop = re.search(r"for app in ([a-z -]+); do", text)
    assert loop and set(loop.group(1).split()) >= set(IMAGES)
    stages = re.findall(
        r"^FROM \S+ AS ([\w-]+)", (REPO / "Dockerfile").read_text("utf-8"), re.MULTILINE
    )
    assert {"agents", "agents-shell"} <= set(loop.group(1).split()) <= set(stages)


@pytest.mark.helm
def test_extra_env_and_join_key_version_reach_the_pods():
    done = helm_template(
        "joinKey=" + "k" * 40,
        "extraEnv.OMNIKRUX_AUDIT_KEEP_DAYS=90",
        "kubernetes.extraEnv.OMNIKRUX_DEBUG_IMAGE=mirror/debug:1",
    )
    assert done.returncode == 0, done.stderr
    names = {}
    for doc in yaml.safe_load_all(done.stdout):
        if doc and doc.get("kind") == "Deployment":
            env = doc["spec"]["template"]["spec"]["containers"][0]["env"]
            names[doc["metadata"]["name"]] = {e["name"]: e.get("value") for e in env}
    kube = next(v for k, v in names.items() if k.endswith("-kubernetes"))
    mon = next(v for k, v in names.items() if k.endswith("-monitoring"))
    assert kube["OMNIKRUX_DEBUG_IMAGE"] == "mirror/debug:1" and "OMNIKRUX_DEBUG_IMAGE" not in mon
    assert kube["OMNIKRUX_AUDIT_KEEP_DAYS"] == mon["OMNIKRUX_AUDIT_KEEP_DAYS"] == "90"
    first, second = (
        helm_template("existingJoinKeySecret=mine", f"joinKeyVersion={v}").stdout for v in "ab"
    )
    assert first != second  # the pod annotation moves with the version
