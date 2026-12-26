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
    # Git-ignored files that a local build could copy, and never a real source file.
    extra = rules[rules.index("frontend/coverage") + 1 :]
    assert "**/secret.key" in extra and "**/*.sqlite" in extra and "**/.git" in extra
    tracked = subprocess.run(
        ["git", "ls-files", "backend/omnikrux", "frontend", "licenses"],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    for pattern in extra:  # `**/` is any number of folders, `*` stays inside one
        regex = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*", "[^/]*")
        assert [f for f in tracked if re.fullmatch(regex, f)] == [], pattern


def test_no_cloud_login_plugin_in_any_image():
    # The hub makes those tokens itself: Google's plugin has no licence to republish it under,
    # and Azure's kubelogin carried known holes.
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "dl.google.com" not in text
    assert "/usr/local/bin/gke-gcloud-auth-plugin" not in text
    assert "GKE_PLUGIN" not in text
    assert "Azure/kubelogin" not in text and "/bin/kubelogin" not in text


def test_pip_setuptools_ignore_covers_only_that_version():
    # The "Python" path matches every image, so the entry also names the one package version.
    text = (REPO / ".trivyignore.yaml").read_text(encoding="utf-8")
    entry = text.split("- id: CVE-2025-47273")[1].split("\n  - id:")[0]
    assert "- pkg:pypi/setuptools@70.3.0" in entry


def test_every_image_ships_licences():
    ignore = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!licenses" in ignore
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    notices = "COPY licenses/ /usr/share/licenses/omnikrux/"
    base = dockerfile[dockerfile.index("AS python\n") :].split("\nFROM ")[0]
    shell = dockerfile[dockerfile.index("AS agents-shell") :].split("\nFROM ")[0]
    assert notices in base and notices in shell
    # A tool's own licence from its source, copied into the image that holds the tool.
    assert 'install -Dm644 LICENSE "/out/licenses/$name/LICENSE"' in dockerfile
    for tool in ("helm", "tofu", "trivy", "kyverno"):
        assert re.search(rf"build-go-tool \S+ .* {tool} \\$", dockerfile, re.MULTILINE), tool
    for name in ("monitoring", "infra", "secops"):
        part = dockerfile[dockerfile.index(f"AS {name}\n") :].split("\nFROM ")[0]
        assert "/out/licenses/ /usr/share/licenses/" in part, name
    # pip in the agent shell: one release pinned by hash, the bundled copy replaced too.
    assert "PIP_SHA256=" in dockerfile and "ensurepip" in shell and "_PIP_VERSION" in shell
    # cosign's licence is kept here, so the one from its source is left out
    assert "rm -r /out/licenses/cosign" in dockerfile
    assert (REPO / "licenses" / "cosign" / "LICENSE").is_file()
    # A version bump without a notices update fails here.
    text = (REPO / "licenses" / "THIRD_PARTY.md").read_text(encoding="utf-8")
    args = dict(re.findall(r"^ARG ([A-Z0-9_]+)=(\S+)\s*$", dockerfile, re.MULTILINE))
    tools = {"HELM": "Helm", "TOFU": "OpenTofu", "TRIVY": "Trivy",
             "COSIGN": "cosign", "KYVERNO": "Kyverno CLI", "KPS_CHART": "kube-prometheus-stack chart",
             "LOKI_CHART": "Loki chart", "ALLOY_CHART": "Alloy chart", "PIP": "pip"}  # fmt: skip
    for key, name in tools.items():
        assert re.search(
            rf"^\| {re.escape(name)} \| {re.escape(args[key + '_VERSION'])} \|", text, re.MULTILINE
        ), name


def test_the_build_leaves_no_lock_file_or_apk_log():
    assert (
        "rm -f /app/.venv/.lock"
        in (REPO / "Dockerfile").read_text(encoding="utf-8").split("AS python")[0]
    )
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert (
        dockerfile.count("rm -f /var/log/apk.log") == 3
    )  # the base, Cloud's git and the agent shell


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


# X181: the agent terminal in the chart, off by default.
KEY = "joinKey=" + "k" * 40


def _render(*sets: str, chart: Path = CHART) -> list[dict]:
    done = helm_template(KEY, *sets, chart=chart)
    assert done.returncode == 0, done.stderr
    return [d for d in yaml.safe_load_all(done.stdout) if d]


def _by(docs: list[dict], kind: str, suffix: str) -> dict:
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"].endswith(suffix))


def _env(deployment: dict) -> dict:
    return {e["name"]: e for e in deployment["spec"]["template"]["spec"]["containers"][0]["env"]}


@pytest.mark.helm
def test_agents_is_off_by_default_and_changes_only_the_join_key():
    docs = _render()
    assert not [d for d in docs if "agents" in d["metadata"]["name"]]
    assert "OMNIKRUX_JOIN_KEY_AGENTS" not in _env(_by(docs, "Deployment", "-hub"))
    assert "agents" not in _env(_by(docs, "Deployment", "-hub"))["OMNIKRUX_APP_HOSTS"]["value"]
    assert "join-key-agents" in _by(docs, "Secret", "-join-key")["data"]


@pytest.mark.helm
def test_agents_on_renders_the_app_and_a_closed_in_shell():
    docs = _render("agents.enabled=true", "extraEnv.SECRET_THING=x")
    app, shell = _by(docs, "Deployment", "-agents"), _by(docs, "Deployment", "-agents-shell")
    assert _env(_by(docs, "Deployment", "-hub"))["OMNIKRUX_JOIN_KEY_AGENTS"]
    assert _env(app)["OMNIKRUX_JOIN_KEY"]["valueFrom"]["secretKeyRef"]["key"] == "join-key-agents"
    assert _env(app)["OMNIKRUX_AGENTS_SHELL"]["value"] == "x-omnikrux-agents-shell:7681"
    pod = shell["spec"]["template"]["spec"]
    [container] = pod["containers"]
    # no join key, no OmniKrux data, no token and none of the global extraEnv (it may hold secrets)
    assert [e["name"] for e in container["env"]] == ["AGENTS_HUB_HOST"]
    assert pod["automountServiceAccountToken"] is False and pod["enableServiceLinks"] is False
    assert shell["spec"]["strategy"] == {"type": "Recreate"}
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert pod["securityContext"]["runAsUser"] == 10001
    mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
    assert set(mounts) == {"/tmp", "/home"}
    volumes = {v["name"]: v for v in pod["volumes"]}
    assert "emptyDir" in volumes[mounts["/tmp"]]
    assert set(volumes) == set(mounts.values())  # nothing else of the release is mounted
    # a fresh volume has no /home/agent: an init container makes it
    [init] = pod["initContainers"]
    assert init["workingDir"] == "/"  # else the runtime makes /home/agent as root
    assert "/home/agent" in " ".join(init["command"])
    assert container["resources"]["limits"] == {"memory": "4Gi", "cpu": "2"}
    claim = _by(docs, "PersistentVolumeClaim", "-agents-shell-home")
    assert claim["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
    assert claim["spec"]["resources"]["requests"]["storage"] == "10Gi"
    assert _by(docs, "Service", "-agents-shell")["spec"]["ports"][0]["port"] == 7681


def _shell_policy(docs: list[dict]) -> dict:
    return _by(docs, "NetworkPolicy", "-agents-shell")["spec"]


@pytest.mark.helm
def test_agents_shell_network_rules():
    docs = _render("agents.enabled=true")
    spec = _shell_policy(docs)
    assert spec["podSelector"]["matchLabels"]["omnikrux/component"] == "agents-shell"
    assert spec["policyTypes"] == ["Ingress", "Egress"]
    # in: the agents app only, its port only
    [rule] = spec["ingress"]
    assert rule["ports"] == [{"port": 7681}]
    assert rule["from"][0]["podSelector"]["matchLabels"]["omnikrux/component"] == "agents"
    # out: DNS, the hub's web port, the internet minus every private range; nothing else
    egress = spec["egress"]
    assert len(egress) == 3
    dns, hub, net = egress
    assert {p["port"] for p in dns["ports"]} == {53}
    assert dns["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == (
        "kube-system"
    )
    assert hub["ports"] == [{"port": 8080, "protocol": "TCP"}]
    assert hub["to"][0]["podSelector"]["matchLabels"]["omnikrux/component"] == "hub"
    assert "namespaceSelector" not in hub["to"][0]
    v4, v6 = (t["ipBlock"] for t in net["to"])
    for cidr in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "169.254.0.0/16",
    ):
        assert cidr in v4["except"]
    assert "168.63.129.16/32" in v4["except"] and "100.100.100.200/32" in v4["except"]
    assert v4["cidr"] == "0.0.0.0/0" and v6["cidr"] == "::/0"
    assert {"fc00::/7", "fe80::/10"} <= set(v6["except"])
    assert "ports" not in net  # the internet on any port, as Compose
    # the hub's internal port 8081 is never opened to the shell
    assert "8081" not in str(egress)
    # the hub's web port admits the shell; its internal port still only the apps
    hub_spec = _by(docs, "NetworkPolicy", "-hub")["spec"]
    shell_rule = next(r for r in hub_spec["ingress"] if r["ports"] == [{"port": 8080}])
    assert shell_rule["from"][0]["podSelector"]["matchLabels"]["omnikrux/component"] == (
        "agents-shell"
    )
    internal = next(r for r in hub_spec["ingress"] if r["ports"] == [{"port": 8081}])
    assert "agents-shell" not in str(internal)
    apps = _by(docs, "NetworkPolicy", "-apps")["spec"]
    # no other pod is allowed to reach the shell: the apps policy never lists it as a source
    assert "agents-shell" not in str(apps["ingress"])


@pytest.mark.helm
def test_agents_shell_egress_allow_opens_single_ranges():
    docs = _render("agents.enabled=true", "agents.shell.egressAllow={10.1.2.3/32}")
    egress = _shell_policy(docs)["egress"]
    assert {"to": [{"ipBlock": {"cidr": "10.1.2.3/32"}}]} in egress


@pytest.mark.helm
def test_agents_with_network_rules_off_renders_none_and_values_say_so():
    assert not [
        d
        for d in _render("agents.enabled=true", "networkPolicy.enabled=false")
        if d["kind"] == "NetworkPolicy"
    ]
    assert "whole cluster" in (CHART / "values.yaml").read_text(encoding="utf-8")


@pytest.mark.helm
def test_agents_shell_reaches_the_hub_through_a_headless_service():
    docs = _render("agents.enabled=true", "hub.service.port=9000")
    direct = _by(docs, "Service", "-hub-direct")
    assert direct["spec"]["clusterIP"] == "None"
    assert direct["spec"]["ports"][0]["port"] == 8080
    env = _env(_by(docs, "Deployment", "-agents-shell"))
    assert env["AGENTS_HUB_HOST"]["value"] == "x-omnikrux-hub-direct"


@pytest.mark.helm
def test_agents_and_every_other_app_pass_the_hardening_checks():
    docs = _render(*(f"{app}.enabled=true" for app in (*APPS, "agents")))
    for pod, container in _containers(docs):
        assert pod["securityContext"]["runAsNonRoot"] is True, container["name"]
        assert container["securityContext"]["readOnlyRootFilesystem"] is True, container["name"]
        assert pod["automountServiceAccountToken"] is False, container["name"]


@pytest.mark.helm
def test_an_old_secret_without_the_agents_key_only_matters_when_agents_is_on(tmp_path):
    chart = shutil.copytree(CHART, tmp_path / "chart")
    secret = chart / "templates" / "secret.yaml"
    lookup = 'lookup "v1" "Secret" .Release.Namespace $name'
    secret.write_text(
        secret.read_text(encoding="utf-8").replace(lookup, ".Values.found"), encoding="utf-8"
    )
    old = [f"found.data.join-key-{app}=x" for app in APPS]
    off = helm_template("existingJoinKeySecret=mine", *old, chart=chart)
    assert off.returncode == 0, off.stderr
    on = helm_template("existingJoinKeySecret=mine", *old, "agents.enabled=true", chart=chart)
    assert on.returncode != 0 and "has no join-key-agents:" in on.stderr


@pytest.mark.helm
def test_the_old_keys_do_not_change_when_agents_arrives():
    on, off = (
        _by(_render(*sets), "Secret", "-join-key")["data"]
        for sets in (("agents.enabled=true",), ())
    )
    assert on == off  # derived from the seed: an upgraded install keeps every key it had
