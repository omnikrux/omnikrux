"""The objects of a Falco OmniKrux installs, one DaemonSet with a pod on every node. They mirror
what the falcosecurity Helm chart 9.2.2 (Apache 2.0) renders with the modern eBPF probe and no
sidekick, as Argo installs it for `falco-test` on the kind cluster; OmniKrux needs no Helm.

The k8saudit option adds the Kubernetes API audit plugin and a NodePort Service the API server
sends its audit events to (only a cluster whose API server you run can be told to)."""

import yaml

VERSION = "0.45.2"
IMAGE = f"docker.io/falcosecurity/falco:{VERSION}"
FALCOCTL_IMAGE = "docker.io/falcosecurity/falcoctl:0.14.3"

NAMESPACE = NAME = "falco"
FALCOCTL_CONFIG = "falco-falcoctl"
WEBHOOK = "falco-k8saudit-webhook"
WEBHOOK_PORT = 9765
WEBHOOK_PATH = "/k8s-audit"
SELECTOR = {"app.kubernetes.io/name": NAME, "app.kubernetes.io/instance": NAME}
LABELS = {"app.kubernetes.io/managed-by": "omnikrux", "app.kubernetes.io/part-of": "falco"}
FOUND_SELECTOR = "app.kubernetes.io/name=falco"  # any Falco, ours or not, in any namespace
PRIVILEGED = {"pod-security.kubernetes.io/enforce": "privileged"}  # Falco reads the kernel

AUDIT_DIR = "/etc/kubernetes/audit"
APISERVER_FLAGS = [
    f"--audit-policy-file={AUDIT_DIR}/policy.yaml",
    f"--audit-webhook-config-file={AUDIT_DIR}/webhook.yaml",
]

_CONTAINER = "ghcr.io/falcosecurity/plugins/plugin/container:0.7.6"
_RULES = ["falco-rules:5"]
_AUDIT_RULES = ["k8saudit-rules:0.16"]
_AUDIT_PLUGIN = ["k8saudit:0.16"]

# The chart's falco.yaml without the k8saudit parts, as Falco reads it.
_FALCO_YAML = """
append_output: [{suggested_output: true}]
base_syscalls: {all: false, custom_set: [], repair: false}
buffer_format_base64: false
buffered_outputs: false
capture: {default_duration: 5000, enabled: false, mode: rules, path_prefix: /tmp/falco}
config_files: [/etc/falco/config.d]
engine:
  kind: modern_ebpf
  modern_ebpf:
    {buf_size_preset: 4, cpus_for_each_buffer: 2, disable_iterators: false, drop_failed_exit: false}
falco_libs:
  snaplen: 80
  thread_table_auto_purging_interval_s: 300
  thread_table_auto_purging_thread_timeout_s: 300
  thread_table_size: 262144
file_output: {enabled: false, filename: ./events.txt, keep_alive: false}
http_output: {enabled: false, url: ""}
json_include_message_property: false
json_include_output_fields_property: true
json_include_output_property: true
json_include_tags_property: true
json_output: true
libs_logger: {enabled: true, severity: info}
load_plugins: [container]
log_level: info
log_stderr: true
log_syslog: true
output_timeout: 2000
outputs_queue: {capacity: 0}
plugins:
- name: container
  library_path: libcontainer.so
  init_config:
    engines:
      bpm: {enabled: true}
      containerd: {enabled: true, sockets: [/run/host-containerd/containerd.sock]}
      cri:
        enabled: true
        sockets:
        - /run/containerd/containerd.sock
        - /run/crio/crio.sock
        - /run/k3s/containerd/containerd.sock
        - /run/host-containerd/containerd.sock
      docker: {enabled: true, sockets: [/var/run/docker.sock]}
      libvirt_lxc: {enabled: true}
      lxc: {enabled: true}
      podman: {enabled: true, sockets: [/run/podman/podman.sock]}
    hooks: [create]
    label_max_len: 100
    with_size: false
plugins_hostinfo: true
priority: debug
program_output: {enabled: false, keep_alive: false, program: ""}
rule_matching: first
rules_files: [/etc/falco/falco_rules.yaml, /etc/falco/falco_rules.local.yaml, /etc/falco/rules.d]
stdout_output: {enabled: true}
syscall_event_drops:
  {actions: [log, alert], max_burst: 1, rate: 0.03333, simulate_drops: false, threshold: 0.1}
syscall_event_timeouts: {max_consecutives: 1000}
syslog_output: {enabled: true}
time_format_iso_8601: false
watch_config_files: true
webserver:
  enabled: true
  k8s_healthz_endpoint: /healthz
  listen_address: 0.0.0.0
  listen_port: 8765
  prometheus_metrics_enabled: false
  ssl_certificate: /etc/falco/falco.pem
  ssl_enabled: false
  threadiness: 0
"""


def falco_yaml(k8saudit: bool) -> str:
    config = yaml.safe_load(_FALCO_YAML)
    if k8saudit:
        config["load_plugins"] = ["k8saudit", "json", "container"]
        config["plugins"][:0] = [
            {
                "name": "k8saudit",
                "library_path": "libk8saudit.so",
                "init_config": "",
                "open_params": f"http://:{WEBHOOK_PORT}{WEBHOOK_PATH}",
            },
            {"name": "json", "library_path": "libjson.so", "init_config": ""},
        ]
        config["rules_files"].insert(2, "/etc/falco/k8s_audit_rules.yaml")
    return yaml.safe_dump(config, sort_keys=False)


def falcoctl_yaml(k8saudit: bool) -> str:
    follow = _RULES + (_AUDIT_RULES if k8saudit else [])
    common = {
        "pluginsDir": "/plugins",
        "rulesfilesDir": "/rulesfiles",
        "stateDir": "/artifactstate",
    }
    config = {
        "artifact": {
            "allowedTypes": ["rulesfile", "plugin"],
            "follow": {
                "every": "168h",
                "falcoversions": "http://localhost:8765/versions",
                "refs": follow,
                **common,
            },
            "install": {
                "refs": follow + (_AUDIT_PLUGIN if k8saudit else []) + [_CONTAINER],
                "resolveDeps": True,
                **common,
            },
        },
        "indexes": [
            {"name": "falcosecurity", "url": "https://falcosecurity.github.io/falcoctl/index.yaml"}
        ],
    }
    return yaml.safe_dump(config, sort_keys=False)


def _meta(name: str, namespace: str | None, **labels: str) -> dict:
    meta = {"name": name, "labels": LABELS | labels}
    if namespace:
        meta["namespace"] = namespace
    return meta


def _host(name: str, path: str) -> dict:
    return {"name": name, "hostPath": {"path": path}}


_SOCKETS = ["/var/run", "/run/podman", "/run/host-containerd", "/run/containerd", "/run/crio",
            "/run/k3s/containerd"]  # fmt: skip
_EMPTY = ["specialized-falco-configs", "plugins-install-dir", "rulesfiles-install-dir",
          "artifact-state-dir", "root-falco-fs"]  # fmt: skip
_ARTIFACT_MOUNTS = [
    {"name": "plugins-install-dir", "mountPath": "/plugins"},
    {"name": "rulesfiles-install-dir", "mountPath": "/rulesfiles"},
    {"name": "falcoctl-config-volume", "mountPath": "/etc/falcoctl"},
    {"name": "artifact-state-dir", "mountPath": "/artifactstate"},
]


def _falcoctl(name: str, verb: str) -> dict:
    return {
        "name": name,
        "image": FALCOCTL_IMAGE,
        "args": ["artifact", verb, "--log-format=json"],
        "volumeMounts": _ARTIFACT_MOUNTS,
    }


def _probe(**more: int) -> dict:
    get = {"path": "/healthz", "port": 8765, "scheme": "HTTP"}
    return {"httpGet": get, "timeoutSeconds": 5, **more}


def _node_name(name: str) -> dict:
    return {"name": name, "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}}


def _daemonset() -> dict:
    falco = {
        "name": "falco",
        "image": IMAGE,
        "args": ["/usr/bin/falco"],
        "env": [
            {"name": "HOST_ROOT", "value": "/host"},
            _node_name("FALCO_HOSTNAME"),
            _node_name("FALCO_K8S_NODE_NAME"),
        ],
        "ports": [{"name": "web", "containerPort": 8765, "protocol": "TCP"}],
        "livenessProbe": _probe(periodSeconds=15, failureThreshold=3),
        "readinessProbe": _probe(periodSeconds=15, failureThreshold=3),
        "startupProbe": _probe(initialDelaySeconds=3, periodSeconds=5, failureThreshold=20),
        "resources": {
            "requests": {"cpu": "100m", "memory": "512Mi"},
            "limits": {"cpu": "1", "memory": "1Gi"},
        },
        "securityContext": {"privileged": True},
        "volumeMounts": [
            *(
                {"name": f"container-engine-socket-{i}", "mountPath": f"/host{path}"}
                for i, path in enumerate(_SOCKETS)
            ),
            {"name": "rulesfiles-install-dir", "mountPath": "/etc/falco"},
            {"name": "plugins-install-dir", "mountPath": "/usr/share/falco/plugins"},
            {"name": "specialized-falco-configs", "mountPath": "/etc/falco/config.d"},
            {"name": "root-falco-fs", "mountPath": "/root/.falco"},
            {"name": "proc-fs", "mountPath": "/host/proc", "readOnly": True},
            {"name": "etc-fs", "mountPath": "/host/etc", "readOnly": True},
            {"name": "sys-fs", "mountPath": "/sys/kernel", "readOnly": True},
            {"name": "falco-yaml", "mountPath": "/etc/falco/falco.yaml", "subPath": "falco.yaml"},
        ],
    }
    config = {"name": NAME, "items": [{"key": "falco.yaml", "path": "falco.yaml"}]}
    falcoctl = {
        "name": FALCOCTL_CONFIG,
        "items": [{"key": "falcoctl.yaml", "path": "falcoctl.yaml"}],
    }
    pod = {
        "serviceAccountName": NAME,
        "tolerations": [
            {"key": f"node-role.kubernetes.io/{role}", "effect": "NoSchedule"}
            for role in ("master", "control-plane")
        ],
        "initContainers": [_falcoctl("falcoctl-artifact-install", "install")],
        "containers": [falco, _falcoctl("falcoctl-artifact-follow", "follow")],
        "volumes": [
            *(_host(f"container-engine-socket-{i}", path) for i, path in enumerate(_SOCKETS)),
            *({"name": name, "emptyDir": {}} for name in _EMPTY),
            _host("etc-fs", "/etc"),
            _host("sys-fs", "/sys/kernel"),
            _host("proc-fs", "/proc"),
            {"name": "falcoctl-config-volume", "configMap": falcoctl},
            {"name": "falco-yaml", "configMap": config},
        ],
    }
    labels = SELECTOR | {"app.kubernetes.io/version": VERSION}
    return {
        "apiVersion": "apps/v1",
        "kind": "DaemonSet",
        "metadata": _meta(NAME, NAMESPACE, **labels),
        "spec": {
            "selector": {"matchLabels": SELECTOR},
            "updateStrategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 1}},
            "template": {"metadata": {"labels": LABELS | SELECTOR}, "spec": pod},
        },
    }


def install_objects(k8saudit: bool) -> list[dict]:
    """Every object of the install, in the order to create them."""
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": _meta(NAMESPACE, None)}
    namespace["metadata"]["labels"] |= PRIVILEGED
    objects = [
        namespace,
        {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": _meta(NAME, NAMESPACE)},
        _configmap(NAME, {"falco.yaml": falco_yaml(k8saudit)}),
        _configmap(FALCOCTL_CONFIG, {"falcoctl.yaml": falcoctl_yaml(k8saudit)}),
    ]
    if k8saudit:
        port = {"name": "k8saudit-webhook", "port": WEBHOOK_PORT, "targetPort": WEBHOOK_PORT,
                "protocol": "TCP"}  # fmt: skip
        objects.append({
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": _meta(WEBHOOK, NAMESPACE),
            "spec": {"type": "NodePort", "selector": SELECTOR, "ports": [port]},
        })  # fmt: skip
    return [*objects, _daemonset()]


def _configmap(name: str, data: dict[str, str]) -> dict:
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": _meta(name, NAMESPACE),
            "data": data}  # fmt: skip


# What the API server sends Falco: changes with their request bodies, everything else as metadata,
# never the content of a Secret, ConfigMap or token, and none of the health checks or watches.
AUDIT_POLICY = """apiVersion: audit.k8s.io/v1
kind: Policy
omitStages: [RequestReceived]
rules:
- level: None
  nonResourceURLs: ["/healthz*", "/livez*", "/readyz*", "/metrics", "/version"]
- level: None
  verbs: [watch]
- level: Metadata
  resources:
  - group: ""
    resources: [secrets, configmaps, serviceaccounts/token]
  - group: authentication.k8s.io
    resources: [tokenreviews]
- level: Request
  verbs: [create, update, patch, delete, deletecollection]
- level: Metadata
"""


def webhook_config(url: str) -> str:
    """The kubeconfig the API server's audit webhook reads: where to send, no credentials."""
    return yaml.safe_dump(
        {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [{"name": "falco", "cluster": {"server": url}}],
            "contexts": [{"name": "falco", "context": {"cluster": "falco", "user": ""}}],
            "current-context": "falco",
            "users": [],
        },
        sort_keys=False,
    )
