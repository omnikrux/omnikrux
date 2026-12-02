"""What the ready-made views looked like before, so an old copy can be matched to its view.

A copy made before OmniKrux remembered where a copy came from (`DashboardReadyOriginRow`) is
matched to its view only by what it still holds: a panel whose id and title are the view's (now or
here) and whose query text is exactly one the view had (`EARLIER`). A query the user wrote is never
taken for an old one, so such a panel is never replaced.

`EARLIER` holds, per view and panel id, the titles and the query texts the view had at the tag
`monitoring-v0.1.0-alpha.1` and at commit `969dcbc` (the Logs overview only at `969dcbc`: it didn't
exist at the tag). It was generated once, not written by hand: each ref's backend was taken with
`git archive <ref> backend/omnikrux`, and that ref's own `build_ready_made` was run for every view,
for Kubernetes, servers and custom projects, with and without Loki, and with no Loki facts, unread
labels and the OpenTelemetry and classic label sets (each with no level label, `level`,
`detected_level` and `severity`); every panel's titles and query texts were collected by id and
pasted here as literals. Never edit them by hand: a view that changes adds its old texts here."""

from typing import NamedTuple

from omnikrux.monitoring.dashboards.ready_made import ReadyKey


class EarlierPanel(NamedTuple):
    """A view panel's titles and query texts at the earlier refs (one id, any of them)."""

    titles: frozenset[str]
    queries: frozenset[str]


EARLIER: dict[ReadyKey, dict[str, EarlierPanel]] = {
    "cluster": {
        "p-1": EarlierPanel(
            titles=frozenset({"Nodes ready"}),
            queries=frozenset(
                {
                    'sum(kube_node_status_condition{condition="Ready",status="true"})',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"Nodes not ready"}),
            queries=frozenset(
                {
                    'count(kube_node_status_condition{condition="Ready",status="true"} == 0) or (sum(kube_node_status_condition{condition="Ready",status="true"}) * 0)',
                    'count(kube_node_status_condition{condition="Ready",status="true"} == 0) or vector(0)',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"Pods running"}),
            queries=frozenset(
                {
                    'sum(kube_pod_status_phase{phase="Running"})',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"Pods not ready"}),
            queries=frozenset(
                {
                    'sum(kube_pod_status_ready{condition="false"})',
                }
            ),
        ),
        "p-5": EarlierPanel(
            titles=frozenset({"CPU requested"}),
            queries=frozenset(
                {
                    'sum(kube_pod_container_resource_requests{resource="cpu"} and on (namespace, pod) kube_pod_info{node!=""} and on (namespace, pod) (kube_pod_status_phase{phase=~"Pending|Running"} == 1)) / sum(kube_node_status_allocatable{resource="cpu"})',
                    'sum(kube_pod_container_resource_requests{resource="cpu"}) / sum(kube_node_status_allocatable{resource="cpu"})',
                }
            ),
        ),
        "p-6": EarlierPanel(
            titles=frozenset({"Memory requested"}),
            queries=frozenset(
                {
                    'sum(kube_pod_container_resource_requests{resource="memory"} and on (namespace, pod) kube_pod_info{node!=""} and on (namespace, pod) (kube_pod_status_phase{phase=~"Pending|Running"} == 1)) / sum(kube_node_status_allocatable{resource="memory"})',
                    'sum(kube_pod_container_resource_requests{resource="memory"}) / sum(kube_node_status_allocatable{resource="memory"})',
                }
            ),
        ),
        "p-7": EarlierPanel(
            titles=frozenset({"Pods by phase"}),
            queries=frozenset(
                {
                    "sort_desc(sum by (phase) (kube_pod_status_phase))",
                    "sum by (phase) (kube_pod_status_phase)",
                }
            ),
        ),
        "p-8": EarlierPanel(
            titles=frozenset({"CPU used by namespace"}),
            queries=frozenset(
                {
                    'sum by (namespace) (rate(container_cpu_usage_seconds_total{container!=""}[$__rate_interval]))',
                }
            ),
        ),
        "p-9": EarlierPanel(
            titles=frozenset({"Memory used by namespace"}),
            queries=frozenset(
                {
                    'sum by (namespace) (container_memory_working_set_bytes{container!=""})',
                }
            ),
        ),
        "p-10": EarlierPanel(
            titles=frozenset({"Restarts in the last hour"}),
            queries=frozenset(
                {
                    "topk(10, sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total[1h])) > 0)",
                }
            ),
        ),
    },
    "nodes": {
        "p-1": EarlierPanel(
            titles=frozenset({"CPU busy"}),
            queries=frozenset(
                {
                    '1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle",instance=~"$instance"}[$__rate_interval]))',
                    '1 - avg by (nodename) (rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]) * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"Memory used"}),
            queries=frozenset(
                {
                    '1 - avg by (nodename) ((node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                    '1 - node_memory_MemAvailable_bytes{instance=~"$instance"} / node_memory_MemTotal_bytes{instance=~"$instance"}',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"Load (1 min)"}),
            queries=frozenset(
                {
                    'avg by (nodename) (node_load1 * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                    'node_load1{instance=~"$instance"}',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"Fullest disk", "Root disk used"}),
            queries=frozenset(
                {
                    '1 - node_filesystem_avail_bytes{mountpoint="/",fstype!="rootfs",instance=~"$instance"} / node_filesystem_size_bytes{mountpoint="/",fstype!="rootfs",instance=~"$instance"}',
                    'max by (nodename) ((1 - node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|nsfs|rootfs"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|nsfs|rootfs"}) * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                }
            ),
        ),
        "p-5": EarlierPanel(
            titles=frozenset({"Network received"}),
            queries=frozenset(
                {
                    'sum by (instance) (rate(node_network_receive_bytes_total{device!~"lo|veth.*|cali.*|cni.*|flannel.*",instance=~"$instance"}[$__rate_interval]))',
                    'sum by (nodename) (rate(node_network_receive_bytes_total{device!~"lo|veth.*|cali.*|cni.*|flannel.*"}[$__rate_interval]) * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                }
            ),
        ),
        "p-6": EarlierPanel(
            titles=frozenset({"Network sent"}),
            queries=frozenset(
                {
                    'sum by (instance) (rate(node_network_transmit_bytes_total{device!~"lo|veth.*|cali.*|cni.*|flannel.*",instance=~"$instance"}[$__rate_interval]))',
                    'sum by (nodename) (rate(node_network_transmit_bytes_total{device!~"lo|veth.*|cali.*|cni.*|flannel.*"}[$__rate_interval]) * on (instance) group_left (nodename) node_uname_info{nodename=~"$node"})',
                }
            ),
        ),
        "p-7": EarlierPanel(
            titles=frozenset({"Node conditions"}),
            queries=frozenset(
                {
                    'kube_node_status_condition{status="true"} == 1',
                }
            ),
        ),
    },
    "namespaces": {
        "p-1": EarlierPanel(
            titles=frozenset({"Pods running"}),
            queries=frozenset(
                {
                    'sum(kube_pod_status_phase{phase="Running",namespace=~"$namespace"})',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"Pods failing"}),
            queries=frozenset(
                {
                    'sum(kube_pod_status_phase{phase=~"Failed|Unknown",namespace=~"$namespace"})',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"Pods by phase"}),
            queries=frozenset(
                {
                    'sort_desc(sum by (phase) (kube_pod_status_phase{namespace=~"$namespace"}))',
                    'sum by (phase) (kube_pod_status_phase{namespace=~"$namespace"})',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"CPU used"}),
            queries=frozenset(
                {
                    'sum by (namespace) (rate(container_cpu_usage_seconds_total{container!="",namespace=~"$namespace"}[$__rate_interval]))',
                }
            ),
        ),
        "p-5": EarlierPanel(
            titles=frozenset({"Memory used"}),
            queries=frozenset(
                {
                    'sum by (namespace) (container_memory_working_set_bytes{container!="",namespace=~"$namespace"})',
                }
            ),
        ),
        "p-6": EarlierPanel(
            titles=frozenset({"Container restarts"}),
            queries=frozenset(
                {
                    'sum by (namespace) (increase(kube_pod_container_status_restarts_total{namespace=~"$namespace"}[$__rate_interval]))',
                    'sum by (namespace) (kube_pod_container_status_restarts_total{namespace=~"$namespace"} - kube_pod_container_status_restarts_total{namespace=~"$namespace"} offset $__interval) > 0',
                }
            ),
        ),
    },
    "workloads": {
        "p-1": EarlierPanel(
            titles=frozenset({"Deployments short of replicas"}),
            queries=frozenset(
                {
                    'count(kube_deployment_spec_replicas{namespace=~"$namespace"} > kube_deployment_status_replicas_available{namespace=~"$namespace"}) or (count(kube_deployment_spec_replicas{namespace=~"$namespace"}) * 0)',
                    'count(kube_deployment_spec_replicas{namespace=~"$namespace"} > kube_deployment_status_replicas_available{namespace=~"$namespace"}) or vector(0)',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"StatefulSets short of replicas"}),
            queries=frozenset(
                {
                    'count(kube_statefulset_replicas{namespace=~"$namespace"} > kube_statefulset_status_replicas_ready{namespace=~"$namespace"}) or (count(kube_statefulset_replicas{namespace=~"$namespace"}) * 0)',
                    'count(kube_statefulset_replicas{namespace=~"$namespace"} > kube_statefulset_status_replicas_ready{namespace=~"$namespace"}) or vector(0)',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"DaemonSets short of Pods"}),
            queries=frozenset(
                {
                    'count(kube_daemonset_status_desired_number_scheduled{namespace=~"$namespace"} > kube_daemonset_status_number_ready{namespace=~"$namespace"}) or (count(kube_daemonset_status_desired_number_scheduled{namespace=~"$namespace"}) * 0)',
                    'count(kube_daemonset_status_desired_number_scheduled{namespace=~"$namespace"} > kube_daemonset_status_number_ready{namespace=~"$namespace"}) or vector(0)',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"Deployments"}),
            queries=frozenset(
                {
                    'kube_deployment_spec_replicas{namespace=~"$namespace"}',
                    'kube_deployment_status_replicas_available{namespace=~"$namespace"}',
                }
            ),
        ),
        "p-5": EarlierPanel(
            titles=frozenset({"CPU by owner", "CPU by workload"}),
            queries=frozenset(
                {
                    'sum by (namespace, owner_name) (rate(container_cpu_usage_seconds_total{container!="",namespace=~"$namespace"}[$__rate_interval]) * on (namespace, pod) group_left (owner_name) kube_pod_owner{namespace=~"$namespace"})',
                    'sum by (namespace, workload) (rate(container_cpu_usage_seconds_total{container!="",namespace=~"$namespace"}[$__rate_interval]) * on (namespace, pod) group_left (workload) max by (namespace, pod, workload) (label_replace(kube_pod_owner{owner_kind!~"ReplicaSet|Node|<none>|",namespace=~"$namespace"}, "workload", "$1", "owner_name", "(.+)") or label_replace(kube_pod_owner{owner_kind="ReplicaSet",namespace=~"$namespace"}, "replicaset", "$1", "owner_name", "(.+)") * on (namespace, replicaset) group_left (workload) label_replace(kube_replicaset_owner{owner_kind="Deployment",namespace=~"$namespace"}, "workload", "$1", "owner_name", "(.+)") or label_replace(kube_pod_owner{owner_kind=~"Node|<none>|",namespace=~"$namespace"}, "workload", "(no owner)", "", "")))',
                }
            ),
        ),
        "p-6": EarlierPanel(
            titles=frozenset({"Memory by owner", "Memory by workload"}),
            queries=frozenset(
                {
                    'sum by (namespace, owner_name) (container_memory_working_set_bytes{container!="",namespace=~"$namespace"} * on (namespace, pod) group_left (owner_name) kube_pod_owner{namespace=~"$namespace"})',
                    'sum by (namespace, workload) (container_memory_working_set_bytes{container!="",namespace=~"$namespace"} * on (namespace, pod) group_left (workload) max by (namespace, pod, workload) (label_replace(kube_pod_owner{owner_kind!~"ReplicaSet|Node|<none>|",namespace=~"$namespace"}, "workload", "$1", "owner_name", "(.+)") or label_replace(kube_pod_owner{owner_kind="ReplicaSet",namespace=~"$namespace"}, "replicaset", "$1", "owner_name", "(.+)") * on (namespace, replicaset) group_left (workload) label_replace(kube_replicaset_owner{owner_kind="Deployment",namespace=~"$namespace"}, "workload", "$1", "owner_name", "(.+)") or label_replace(kube_pod_owner{owner_kind=~"Node|<none>|",namespace=~"$namespace"}, "workload", "(no owner)", "", "")))',
                }
            ),
        ),
    },
    "pods": {
        "p-1": EarlierPanel(
            titles=frozenset({"Pods not ready"}),
            queries=frozenset(
                {
                    'kube_pod_status_ready{condition="false",namespace=~"$namespace",pod=~"$pod"} == 1',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"Waiting reasons"}),
            queries=frozenset(
                {
                    'sum by (namespace, pod, reason) (kube_pod_container_status_waiting_reason{namespace=~"$namespace",pod=~"$pod"}) > 0',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"CPU by Pod"}),
            queries=frozenset(
                {
                    'sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{container!="",namespace=~"$namespace",pod=~"$pod"}[$__rate_interval]))',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"Memory by Pod"}),
            queries=frozenset(
                {
                    'sum by (namespace, pod) (container_memory_working_set_bytes{container!="",namespace=~"$namespace",pod=~"$pod"})',
                }
            ),
        ),
        "p-5": EarlierPanel(
            titles=frozenset({"Restarts"}),
            queries=frozenset(
                {
                    'sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total{namespace=~"$namespace",pod=~"$pod"}[$__rate_interval]))',
                    'sum by (namespace, pod) (kube_pod_container_status_restarts_total{namespace=~"$namespace",pod=~"$pod"} - kube_pod_container_status_restarts_total{namespace=~"$namespace",pod=~"$pod"} offset $__interval) > 0',
                }
            ),
        ),
        "p-6": EarlierPanel(
            titles=frozenset({"CPU throttled"}),
            queries=frozenset(
                {
                    'sum by (namespace, pod) (rate(container_cpu_cfs_throttled_periods_total{container!="",namespace=~"$namespace",pod=~"$pod"}[$__rate_interval])) / sum by (namespace, pod) (rate(container_cpu_cfs_periods_total{container!="",namespace=~"$namespace",pod=~"$pod"}[$__rate_interval]))',
                }
            ),
        ),
        "p-7": EarlierPanel(
            titles=frozenset({"Logs"}),
            queries=frozenset(
                {
                    '{k8s_namespace_name=~"$namespace", k8s_pod_name=~"$pod"}',
                    '{namespace=~"$namespace", pod=~"$pod"}',
                }
            ),
        ),
    },
    "logs": {
        "p-1": EarlierPanel(
            titles=frozenset({"Log lines per second"}),
            queries=frozenset(
                {
                    'sum by (k8s_namespace_name) (rate({k8s_namespace_name=~".+"}[$__rate_interval]))',
                    'sum by (namespace) (rate({namespace=~".+"}[$__rate_interval]))',
                }
            ),
        ),
        "p-2": EarlierPanel(
            titles=frozenset({"Errors and warnings"}),
            queries=frozenset(
                {
                    'sum by (detected_level) (count_over_time({k8s_namespace_name=~".+", detected_level=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum by (detected_level) (count_over_time({namespace=~".+", detected_level=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum by (level) (count_over_time({k8s_namespace_name=~".+", level=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum by (level) (count_over_time({namespace=~".+", level=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum by (severity) (count_over_time({k8s_namespace_name=~".+", severity=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum by (severity) (count_over_time({namespace=~".+", severity=~"(?i)(error|err|fatal|critical|crit|warn|warning)"}[$__interval]))',
                    'sum(count_over_time({k8s_namespace_name=~".+"} |~ "(?i)(error|fatal|panic)" [$__interval]))',
                    'sum(count_over_time({k8s_namespace_name=~".+"} |~ "(?i)warn" [$__interval]))',
                    'sum(count_over_time({namespace=~".+"} |~ "(?i)(error|fatal|panic)" [$__interval]))',
                    'sum(count_over_time({namespace=~".+"} |~ "(?i)warn" [$__interval]))',
                }
            ),
        ),
        "p-3": EarlierPanel(
            titles=frozenset({"Noisiest streams"}),
            queries=frozenset(
                {
                    'topk(10, sum by (k8s_namespace_name) (count_over_time({k8s_namespace_name=~".+"}[$__range])))',
                    'topk(10, sum by (namespace) (count_over_time({namespace=~".+"}[$__range])))',
                }
            ),
        ),
        "p-4": EarlierPanel(
            titles=frozenset({"Recent error lines"}),
            queries=frozenset(
                {
                    '{k8s_namespace_name=~".+", detected_level=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{k8s_namespace_name=~".+", level=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{k8s_namespace_name=~".+", severity=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{k8s_namespace_name=~".+"} |~ "(?i)(error|fatal|panic)"',
                    '{namespace=~".+", detected_level=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{namespace=~".+", level=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{namespace=~".+", severity=~"(?i)(error|err|fatal|critical|crit)"}',
                    '{namespace=~".+"} |~ "(?i)(error|fatal|panic)"',
                }
            ),
        ),
    },
}


class EarlierVariable(NamedTuple):
    """A view variable as it was at an earlier ref: what tells it apart, and its source's type."""

    name: str
    label: str
    label_name: str
    match: str
    source: str


# The variables each view had at `monitoring-v0.1.0-alpha.1` and `969dcbc`, generated the same
# way as `EARLIER` (each ref's own `build_ready_made`, every kind, Loki and label set). A copy's
# variable that is one of these, unchanged, is the view's: an update replaces it with the view's
# current one (Node health named its node variable `instance` at alpha.1, `node` since).
EARLIER_VARIABLES: dict[ReadyKey, frozenset[EarlierVariable]] = {
    "nodes": frozenset(
        {
            EarlierVariable("instance", "Node", "instance", "node_uname_info", "prometheus"),
            EarlierVariable("node", "Node", "nodename", "node_uname_info", "prometheus"),
        }
    ),
    "namespaces": frozenset(
        {
            EarlierVariable(
                "namespace", "Namespace", "namespace", "kube_namespace_status_phase", "prometheus"
            ),
        }
    ),
    "workloads": frozenset(
        {
            EarlierVariable(
                "namespace", "Namespace", "namespace", "kube_namespace_status_phase", "prometheus"
            ),
        }
    ),
    "pods": frozenset(
        {
            EarlierVariable(
                "namespace", "Namespace", "namespace", "kube_namespace_status_phase", "prometheus"
            ),
            EarlierVariable(
                "pod", "Pod", "pod", 'kube_pod_info{namespace=~"$namespace"}', "prometheus"
            ),
        }
    ),
}
