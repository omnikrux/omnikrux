"""The objects of a Wazuh OmniKrux installs: one indexer, one manager, no dashboard, and the agent
DaemonSet. Written by OmniKrux from Wazuh's documented settings (images, environment, paths);
nothing here is copied from Wazuh's own deployment files."""

import base64
import re
from xml.etree import ElementTree

VERSION = "4.14.11"
INDEXER_IMAGE = f"wazuh/wazuh-indexer:{VERSION}"
MANAGER_IMAGE = f"wazuh/wazuh-manager:{VERSION}"
AGENT_IMAGE = f"wazuh/wazuh-agent:{VERSION}"

LABELS = {"app.kubernetes.io/managed-by": "omnikrux", "app.kubernetes.io/part-of": "wazuh"}
INSTALLED_SELECTOR = "app.kubernetes.io/managed-by=omnikrux,app.kubernetes.io/part-of=wazuh"

INDEXER = "wazuh-indexer"
MANAGER = "wazuh-manager"
AGENTS_SERVICE = "wazuh-agents"  # 1514 and 1515, of the type the plan chose
AGENT = "wazuh-agent"
CERTS = "wazuh-certs"
LOGINS = "wazuh-logins"
SOURCES = "wazuh-sources"  # Security's source secret files, at SOURCES_DIR/<name>
MANAGER_CONFIG = "wazuh-manager-config"
INDEXER_CONFIG = "wazuh-indexer-config"
API_USER = "omnikrux"
INDEXER_USER = "admin"
SOURCES_DIR = "/var/ossec/etc/omnikrux"
CA_PATH = "/etc/ssl/omnikrux/root-ca.pem"
SERVICE_TYPES = ("ClusterIP", "NodePort", "LoadBalancer")
INDEXER_GIB, MANAGER_GIB = 20, 5

_CONF = "/usr/share/wazuh-indexer/config"


def _meta(name: str, namespace: str | None, **labels: str) -> dict:
    meta = {"name": name, "labels": LABELS | labels}
    if namespace:
        meta["namespace"] = namespace
    return meta


def secret(name: str, namespace: str, data: dict[str, str]) -> dict:
    encoded = {k: base64.b64encode(v.encode()).decode() for k, v in data.items()}
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": _meta(name, namespace),
        "type": "Opaque",
        "data": encoded,
    }


def _configmap(name: str, namespace: str, data: dict[str, str]) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": _meta(name, namespace),
        "data": data,
    }


def _service(name: str, namespace: str, ports: list[tuple[str, int]], kind="ClusterIP", app=None):
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": _meta(name, namespace),
        "spec": {
            "type": kind,
            "selector": {"app.kubernetes.io/name": app or name},
            "ports": [{"name": n, "port": p, "targetPort": p, "protocol": "TCP"} for n, p in ports],
        },
    }


def _env_secret(name: str, secret_name: str, key: str) -> dict:
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret_name, "key": key}}}


def _file(volume: str, path: str, sub: str, read_only=True) -> dict:
    return {"name": volume, "mountPath": path, "subPath": sub, "readOnly": read_only}


def _statefulset(name: str, namespace: str, pod: dict, gib: int) -> dict:
    labels = {"app.kubernetes.io/name": name}
    return {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": _meta(name, namespace, **labels),
        "spec": {
            "serviceName": name,
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "template": {"metadata": {"labels": LABELS | labels}, "spec": pod},
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": "data", "labels": LABELS},
                    "spec": {
                        "accessModes": ["ReadWriteOnce"],
                        "resources": {"requests": {"storage": f"{gib}Gi"}},
                    },
                }
            ],
        },
    }


def opensearch_yml() -> str:
    certs = f"{_CONF}/certs"
    return f"""network.host: "0.0.0.0"
node.name: "{INDEXER}"
cluster.name: "omnikrux-wazuh"
path.data: /var/lib/wazuh-indexer
path.logs: /var/log/wazuh-indexer
discovery.type: single-node
compatibility.override_main_response_version: true
node.store.allow_mmap: false
plugins.security.ssl.http.enabled: true
plugins.security.ssl.http.pemcert_filepath: {certs}/indexer.pem
plugins.security.ssl.http.pemkey_filepath: {certs}/indexer-key.pem
plugins.security.ssl.http.pemtrustedcas_filepath: {certs}/root-ca.pem
plugins.security.ssl.transport.pemcert_filepath: {certs}/indexer.pem
plugins.security.ssl.transport.pemkey_filepath: {certs}/indexer-key.pem
plugins.security.ssl.transport.pemtrustedcas_filepath: {certs}/root-ca.pem
plugins.security.ssl.transport.enforce_hostname_verification: false
plugins.security.allow_default_init_securityindex: true
plugins.security.nodes_dn:
  - "CN={INDEXER},O=OmniKrux"
plugins.security.authcz.admin_dn: []
plugins.security.restapi.roles_enabled: ["all_access"]
"""


# The demo users in the image have known passwords: only `admin`, with ours, is left.
USERS_SCRIPT = f"""set -e
HASH=$(JAVA_HOME=/usr/share/wazuh-indexer/jdk sh \\
  /usr/share/wazuh-indexer/plugins/opensearch-security/tools/hash.sh -p "$OMNIKRUX_PASSWORD" \\
  | tail -n 1)
cat > /work/internal_users.yml <<EOF
_meta:
  type: "internalusers"
  config_version: 2
{INDEXER_USER}:
  hash: "$HASH"
  reserved: true
  backend_roles:
    - "admin"
EOF
"""


def ossec_conf(namespace: str) -> str:
    return f"""<ossec_config>
  <global>
    <jsonout_output>yes</jsonout_output>
    <alerts_log>yes</alerts_log>
    <logall>no</logall>
    <logall_json>no</logall_json>
    <email_notification>no</email_notification>
    <agents_disconnection_time>10m</agents_disconnection_time>
    <agents_disconnection_alert_time>0</agents_disconnection_alert_time>
  </global>
  <alerts>
    <log_alert_level>3</log_alert_level>
    <email_alert_level>12</email_alert_level>
  </alerts>
  <logging>
    <log_format>plain</log_format>
  </logging>
  <remote>
    <connection>secure</connection>
    <port>1514</port>
    <protocol>tcp</protocol>
    <queue_size>131072</queue_size>
  </remote>
  <vulnerability-detection>
    <enabled>yes</enabled>
    <index-status>yes</index-status>
    <feed-update-interval>60m</feed-update-interval>
  </vulnerability-detection>
  <indexer>
    <enabled>yes</enabled>
    <hosts>
      <host>https://{INDEXER}.{namespace}.svc:9200</host>
    </hosts>
    <ssl>
      <certificate_authorities>
        <ca>{CA_PATH}</ca>
      </certificate_authorities>
    </ssl>
  </indexer>
  <ruleset>
    <decoder_dir>ruleset/decoders</decoder_dir>
    <rule_dir>ruleset/rules</rule_dir>
    <rule_exclude>0215-policy_rules.xml</rule_exclude>
    <list>etc/lists/audit-keys</list>
    <list>etc/lists/amazon/aws-eventnames</list>
    <list>etc/lists/security-eventchannel</list>
    <list>etc/lists/malicious-ioc/malware-hashes</list>
    <list>etc/lists/malicious-ioc/malicious-ip</list>
    <list>etc/lists/malicious-ioc/malicious-domains</list>
    <decoder_dir>etc/decoders</decoder_dir>
    <rule_dir>etc/rules</rule_dir>
  </ruleset>
  <auth>
    <disabled>no</disabled>
    <port>1515</port>
    <use_source_ip>no</use_source_ip>
    <purge>yes</purge>
    <use_password>yes</use_password>
    <ssl_verify_host>no</ssl_verify_host>
    <ssl_manager_cert>etc/sslmanager.cert</ssl_manager_cert>
    <ssl_manager_key>etc/sslmanager.key</ssl_manager_key>
    <ssl_auto_negotiate>no</ssl_auto_negotiate>
    <!-- a restarted agent pod enrolls again under its node's name -->
    <force>
      <enabled>yes</enabled>
      <key_mismatch>yes</key_mismatch>
      <disconnected_time enabled="no">1h</disconnected_time>
      <after_registration_time>0</after_registration_time>
    </force>
  </auth>
</ossec_config>
"""


def _indexer(namespace: str) -> dict:
    users = "/usr/share/wazuh-indexer/config/opensearch-security/internal_users.yml"
    pod = {
        "securityContext": {"runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000},
        "initContainers": [
            {
                "name": "users",
                "image": INDEXER_IMAGE,
                "command": ["bash", "-c", USERS_SCRIPT],
                "env": [_env_secret("OMNIKRUX_PASSWORD", LOGINS, "indexer-password")],
                "volumeMounts": [{"name": "work", "mountPath": "/work"}],
            }
        ],
        "containers": [
            {
                "name": "indexer",
                "image": INDEXER_IMAGE,
                "env": [{"name": "OPENSEARCH_JAVA_OPTS", "value": "-Xms1g -Xmx1g"}],
                "ports": [{"name": "https", "containerPort": 9200}],
                "resources": {
                    "requests": {"cpu": "1", "memory": "2Gi"},
                    "limits": {"memory": "4Gi"},
                },
                "readinessProbe": {"tcpSocket": {"port": 9200}, "periodSeconds": 10},
                "volumeMounts": [
                    {"name": "data", "mountPath": "/var/lib/wazuh-indexer"},
                    {"name": "certs", "mountPath": f"{_CONF}/certs", "readOnly": True},
                    _file("config", f"{_CONF}/opensearch.yml", "opensearch.yml"),
                    _file("work", users, "internal_users.yml"),
                ],
            }
        ],
        "volumes": [
            {"name": "work", "emptyDir": {}},
            {"name": "config", "configMap": {"name": INDEXER_CONFIG}},
            {
                "name": "certs",
                "secret": {
                    "secretName": CERTS,
                    "defaultMode": 0o440,
                    "items": [
                        {"key": k, "path": k}
                        for k in ("root-ca.pem", "indexer.pem", "indexer-key.pem")
                    ],
                },
            },
        ],
    }
    return _statefulset(INDEXER, namespace, pod, INDEXER_GIB)


def _manager(namespace: str) -> dict:
    ssl = "/wazuh-config-mount/api/configuration/ssl"
    defaults = "/var/ossec/data_tmp/permanent/var/ossec/etc"
    pod = {
        # The image fills an empty /var/ossec/etc only; SOURCES_DIR inside it is never empty.
        "initContainers": [
            {
                "name": "seed-etc",
                "image": MANAGER_IMAGE,
                "command": [
                    "sh",
                    "-c",
                    f"[ -f /seed/.seeded ] || {{ cp -an {defaults}/. /seed/ && touch /seed/.seeded; }}",
                ],
                "volumeMounts": [{"name": "data", "mountPath": "/seed", "subPath": "etc"}],
            }
        ],
        "containers": [
            {
                "name": "manager",
                "image": MANAGER_IMAGE,
                "env": [
                    {"name": "INDEXER_URL", "value": f"https://{INDEXER}.{namespace}.svc:9200"},
                    {"name": "INDEXER_USERNAME", "value": INDEXER_USER},
                    _env_secret("INDEXER_PASSWORD", LOGINS, "indexer-password"),
                    {"name": "FILEBEAT_SSL_VERIFICATION_MODE", "value": "full"},
                    {"name": "SSL_CERTIFICATE_AUTHORITIES", "value": CA_PATH},
                    # The image turns the default API users off once this one exists.
                    {"name": "API_USERNAME", "value": API_USER},
                    _env_secret("API_PASSWORD", LOGINS, "api-password"),
                ],
                "ports": [
                    {"name": "agents", "containerPort": 1514},
                    {"name": "enroll", "containerPort": 1515},
                    {"name": "api", "containerPort": 55000},
                ],
                "resources": {
                    "requests": {"cpu": "500m", "memory": "1Gi"},
                    "limits": {"memory": "2Gi"},
                },
                "readinessProbe": {"tcpSocket": {"port": 55000}, "periodSeconds": 10},
                "volumeMounts": [
                    {"name": "data", "mountPath": "/var/ossec/etc", "subPath": "etc"},
                    {"name": "data", "mountPath": "/var/ossec/logs", "subPath": "logs"},
                    {"name": "data", "mountPath": "/var/ossec/queue", "subPath": "queue"},
                    {
                        "name": "data",
                        "mountPath": "/var/ossec/api/configuration",
                        "subPath": "api-configuration",
                    },
                    # copied over /var/ossec by the image at every start
                    _file("config", "/wazuh-config-mount/etc/ossec.conf", "ossec.conf"),
                    _file("logins", "/wazuh-config-mount/etc/authd.pass", "enrollment-password"),
                    _file("certs", f"{ssl}/server.crt", "manager.pem"),
                    _file("certs", f"{ssl}/server.key", "manager-key.pem"),
                    _file("certs", CA_PATH, "root-ca.pem"),
                    {"name": "sources", "mountPath": SOURCES_DIR, "readOnly": True},
                ],
            }
        ],
        "volumes": [
            {"name": "config", "configMap": {"name": MANAGER_CONFIG}},
            {"name": "logins", "secret": {"secretName": LOGINS, "defaultMode": 0o440}},
            {"name": "certs", "secret": {"secretName": CERTS, "defaultMode": 0o440}},
            {
                "name": "sources",
                "secret": {"secretName": SOURCES, "defaultMode": 0o440, "optional": True},
            },
        ],
    }
    return _statefulset(MANAGER, namespace, pod, MANAGER_GIB)


HOST_LOGS = ("syslog", "messages", "auth.log", "secure")  # Debian and Red Hat names
# The agent image runs /entrypoint-scripts/*.sh before it starts: this one adds the node's logs.
_AGENT_LOGS = "".join(
    f"  <localfile><log_format>syslog</log_format><location>/host/var/log/{f}</location></localfile>\n"
    for f in HOST_LOGS
)
AGENT_SCRIPT = (
    "grep -q /host/var/log /var/ossec/etc/ossec.conf"
    f" || printf '<ossec_config>\\n%s</ossec_config>\\n' '{_AGENT_LOGS}' >> /var/ossec/etc/ossec.conf\n"
)


def agent_objects(namespace: str, manager: str, group: str, enrollment: str) -> list[dict]:
    """The agent on every node: the node's name is its agent name, the host's logs read only."""
    labels = {"app.kubernetes.io/name": AGENT}
    pod = {
        "tolerations": [{"operator": "Exists"}],  # control plane nodes too
        "containers": [
            {
                "name": "agent",
                "image": AGENT_IMAGE,
                "env": [
                    {"name": "WAZUH_MANAGER_SERVER", "value": manager},
                    {"name": "WAZUH_MANAGER_PORT", "value": "1514"},
                    {"name": "WAZUH_REGISTRATION_SERVER", "value": manager},
                    {"name": "WAZUH_REGISTRATION_PORT", "value": "1515"},
                    _env_secret("WAZUH_REGISTRATION_PASSWORD", AGENT, "enrollment-password"),
                    {
                        "name": "WAZUH_AGENT_NAME",
                        "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}},
                    },
                    {"name": "WAZUH_AGENT_GROUP", "value": group},
                ],
                "resources": {
                    "requests": {"cpu": "50m", "memory": "128Mi"},
                    "limits": {"memory": "512Mi"},
                },
                "volumeMounts": [
                    {"name": "host-logs", "mountPath": "/host/var/log", "readOnly": True},
                    {"name": "scripts", "mountPath": "/entrypoint-scripts", "readOnly": True},
                ],
            }
        ],
        "volumes": [
            {"name": "host-logs", "hostPath": {"path": "/var/log", "type": "Directory"}},
            {"name": "scripts", "configMap": {"name": AGENT}},
        ],
    }
    return [
        secret(AGENT, namespace, {"enrollment-password": enrollment}),
        _configmap(AGENT, namespace, {"host-logs.sh": AGENT_SCRIPT}),
        {
            "apiVersion": "apps/v1",
            "kind": "DaemonSet",
            "metadata": _meta(AGENT, namespace, **labels),
            "spec": {
                "selector": {"matchLabels": labels},
                "template": {"metadata": {"labels": LABELS | labels}, "spec": pod},
            },
        },
    ]


def install_objects(
    namespace: str,
    service_type: str,
    agents_on_nodes: bool,
    agent_group: str,
    certs: dict[str, str],
    logins: dict[str, str],
) -> list[dict]:
    """Every object of the install, in the order to create them."""
    objects = [
        {"apiVersion": "v1", "kind": "Namespace", "metadata": _meta(namespace, None)},
        secret(CERTS, namespace, certs),
        secret(LOGINS, namespace, logins),
        secret(SOURCES, namespace, {}),
        _configmap(INDEXER_CONFIG, namespace, {"opensearch.yml": opensearch_yml()}),
        _configmap(MANAGER_CONFIG, namespace, {"ossec.conf": ossec_conf(namespace)}),
        _service(INDEXER, namespace, [("https", 9200)]),
        _service(MANAGER, namespace, [("api", 55000)]),
        _service(
            AGENTS_SERVICE, namespace, [("agents", 1514), ("enroll", 1515)], service_type, MANAGER
        ),
        _indexer(namespace),
        _manager(namespace),
    ]
    if agents_on_nodes:
        address = f"{AGENTS_SERVICE}.{namespace}.svc"
        objects += agent_objects(namespace, address, agent_group, logins["enrollment-password"])
    return objects


# The config blocks Security adds: each its own ossec_config section, between its markers,
# after the main section (Wazuh reads every section of the file).
# Security's ids are `<tag>:<account id>:<name>`; never "--", which would end the XML comment.
SOURCE_ID = re.compile(r"(?!.*--)[A-Za-z0-9][A-Za-z0-9._:@/-]{0,199}")
SECRET_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,59}")  # never . or ..
GROUP = re.compile(r"[A-Za-z0-9._-]{1,64}")
_MARKER = re.compile(r"<!-- omnikrux:(\S+) -->")
END = "</ossec_config>"


def block_problem(block: str) -> str | None:
    """Why `block` can't go into the manager's config, or None."""
    if len(block) > 64_000:
        return "The block is over 64 KB."
    if re.search(r"<!DOCTYPE|<!ENTITY|<\?|omnikrux:|ossec_config", block, re.IGNORECASE):
        return "The block holds a declaration, a marker or an ossec_config tag."
    try:
        ElementTree.fromstring(f"<root>{block}</root>")
    except ElementTree.ParseError as exc:
        return f"The block is not well formed XML: {exc}."
    return None


def sources_in(conf: str) -> list[str]:
    return _MARKER.findall(conf)


def with_block(conf: str, source_id: str, block: str) -> str:
    """`conf` with the block of `source_id` replaced, or added at the end."""
    start, end = f"<!-- omnikrux:{source_id} -->", f"<!-- /omnikrux:{source_id} -->"
    text = f"{start}\n<ossec_config>\n{block.strip()}\n</ossec_config>\n{end}\n"
    if start in conf and end in conf:
        before, _, rest = conf.partition(start)
        return before + text + rest.partition(end)[2].lstrip("\n")
    if END not in conf:
        raise ValueError("the manager's config has no closing ossec_config tag")
    return conf.rstrip() + "\n" + text  # after the last section and any block's end marker
