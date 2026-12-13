"""Write the code from what the cloud has (spec 5.4): OpenTofu writes every argument it read for
an import block (`plan -generate-config-out`); this cuts that down to what a reader needs and
puts back only what the plan says differs. Pure functions over OpenTofu's own canonical text:
values are kept as OpenTofu wrote them, never rewritten, so a value can't turn into code.

The fix rules per type (what to keep, what never to write) come from recorded provider output:
`tests/infra/codify/` holds the recording the tests check them against."""

import copy
import json
import re
import zlib
from dataclasses import dataclass, field

from omnikrux.infra import catalog
from omnikrux.infra.codegen import (
    aws,
    azure,
    cloudflare,
    digitalocean,
    gcp,
    hetzner,
    oci,
    proxmox,
    vsphere,
)
from omnikrux.infra.codegen.hcl import block, quote


def _last(native: str) -> str:
    return re.split(r"[:/]", native.removesuffix(":*"))[-1]


def _arn(native: str) -> str:
    return native  # an AWS ARN, as the scan holds it


def _arm(native: str) -> str:
    return azure.import_id("", native)  # the full ARM id, spelled as azurerm parses it


def _asset(native: str) -> str:
    return gcp.import_id("", native)  # `projects/p/zones/z/instances/web`, a bucket's name


def _hid(native: str) -> str:
    return hetzner.import_id("", native)


def _did(native: str) -> str:
    return digitalocean.import_id("", native)


def _cfid(native: str) -> str:
    return cloudflare.import_id("", native)


def _pve(native: str) -> str:
    """`qemu/100` as VM number 100 (import_id adds the node), `sdn/vnets/v1/subnets/x` as
    `v1/x`, `nodes/pve/bridges/vmbr0` as `pve:vmbr0`, `groups/web` as `web`."""
    parts = native.split("/")
    if parts[0] == "nodes":
        return f"{parts[1]}:{parts[3]}"
    if parts[0] == "sdn":
        return "/".join(parts[2::2])
    if parts[0] == "cluster":
        return "cluster"
    return parts[1]


def _ocid(native: str) -> str:
    return native  # Oracle imports by the OCID the scan holds; a bucket by its path, see import_id


# Our type to the provider's type and how its import id comes from the scan's id (an ARN).
# A type missing here is "Needs you": OmniKrux can't write code for it yet.
TYPES = {
    "ec2:vpc": ("aws_vpc", _last), "ec2:subnet": ("aws_subnet", _last),
    "ec2:security-group": ("aws_security_group", _last),
    "ec2:internet-gateway": ("aws_internet_gateway", _last),
    "ec2:route-table": ("aws_route_table", _last), "ec2:natgateway": ("aws_nat_gateway", _last),
    "ec2:elastic-ip": ("aws_eip", _last), "ec2:vpc-endpoint": ("aws_vpc_endpoint", _last),
    "ec2:transit-gateway": ("aws_ec2_transit_gateway", _last),
    "ec2:transit-gateway-attachment": ("aws_ec2_transit_gateway_vpc_attachment", _last),
    "ec2:instance": ("aws_instance", _last), "ec2:volume": ("aws_ebs_volume", _last),
    "ec2:launch-template": ("aws_launch_template", _last),
    "rds:db": ("aws_db_instance", _last), "rds:cluster": ("aws_rds_cluster", _last),
    "s3:bucket": ("aws_s3_bucket", _last), "iam:role": ("aws_iam_role", _last),
    "iam:user": ("aws_iam_user", _last), "iam:policy": ("aws_iam_policy", _arn),
    "lambda:function": ("aws_lambda_function", _last),
    "dynamodb:table": ("aws_dynamodb_table", _last), "sns:topic": ("aws_sns_topic", _arn),
    "logs:log-group": ("aws_cloudwatch_log_group", _last), "kms:key": ("aws_kms_key", _last),
    "secretsmanager:secret": ("aws_secretsmanager_secret", _arn),
    "ecr:repository": ("aws_ecr_repository", _last),
    "cloudwatch:alarm": ("aws_cloudwatch_metric_alarm", _last),
    "eks:cluster": ("aws_eks_cluster", _last), "ecs:cluster": ("aws_ecs_cluster", _last),
    "elasticache:cluster": ("aws_elasticache_cluster", _last),
    "elasticloadbalancing:loadbalancer": ("aws_lb", _arn),
    "route53:hostedzone": ("aws_route53_zone", _last),
    "acm:certificate": ("aws_acm_certificate", _arn),
    "elasticfilesystem:file-system": ("aws_efs_file_system", _last),
    "backup:backup-vault": ("aws_backup_vault", _last),
    "apigateway:restapis": ("aws_api_gateway_rest_api", _last),
    "apigateway:apis": ("aws_apigatewayv2_api", _last),
    "cloudfront:distribution": ("aws_cloudfront_distribution", _last),
    # Azure: our type to the azurerm type; the import id is the full ARM resource id.
    "microsoft.compute/virtualmachines": ("azurerm_linux_virtual_machine", _arm),
    "microsoft.compute/disks": ("azurerm_managed_disk", _arm),
    "microsoft.network/virtualnetworks": ("azurerm_virtual_network", _arm),
    "microsoft.network/networksecuritygroups": ("azurerm_network_security_group", _arm),
    "microsoft.network/networkinterfaces": ("azurerm_network_interface", _arm),
    "microsoft.network/publicipaddresses": ("azurerm_public_ip", _arm),
    "microsoft.network/routetables": ("azurerm_route_table", _arm),
    "microsoft.network/natgateways": ("azurerm_nat_gateway", _arm),
    "microsoft.network/loadbalancers": ("azurerm_lb", _arm),
    "microsoft.network/dnszones": ("azurerm_dns_zone", _arm),
    "microsoft.storage/storageaccounts": ("azurerm_storage_account", _arm),
    "microsoft.keyvault/vaults": ("azurerm_key_vault", _arm),
    "microsoft.managedidentity/userassignedidentities": ("azurerm_user_assigned_identity", _arm),
    "microsoft.containerregistry/registries": ("azurerm_container_registry", _arm),
    "microsoft.containerservice/managedclusters": ("azurerm_kubernetes_cluster", _arm),
    "microsoft.dbforpostgresql/flexibleservers": ("azurerm_postgresql_flexible_server", _arm),
    "microsoft.dbformysql/flexibleservers": ("azurerm_mysql_flexible_server", _arm),
    "microsoft.sql/servers": ("azurerm_mssql_server", _arm),
    "microsoft.cache/redis": ("azurerm_redis_cache", _arm),
    "microsoft.web/serverfarms": ("azurerm_service_plan", _arm),
    "microsoft.operationalinsights/workspaces": ("azurerm_log_analytics_workspace", _arm),
    # Google Cloud: the asset name's path, which is what the google provider imports by.
    # shortcut: node pools are left to Needs you (their cluster's code lists them), add
    # google_container_node_pool when a recording shows the two written apart.
    "compute.googleapis.com/Network": ("google_compute_network", _asset),
    "compute.googleapis.com/Subnetwork": ("google_compute_subnetwork", _asset),
    "compute.googleapis.com/Firewall": ("google_compute_firewall", _asset),
    "compute.googleapis.com/Instance": ("google_compute_instance", _asset),
    "compute.googleapis.com/Disk": ("google_compute_disk", _asset),
    "sqladmin.googleapis.com/Instance": ("google_sql_database_instance", _asset),
    "storage.googleapis.com/Bucket": ("google_storage_bucket", _asset),
    "container.googleapis.com/Cluster": ("google_container_cluster", _asset),
    "dns.googleapis.com/ManagedZone": ("google_dns_managed_zone", _asset),
    # Oracle Cloud: the OCID, except a bucket (`n/<namespace>/b/<name>`, from the scan's cells)
    "Vcn": ("oci_core_vcn", _ocid), "Subnet": ("oci_core_subnet", _ocid),
    "SecurityList": ("oci_core_security_list", _ocid),
    "NetworkSecurityGroup": ("oci_core_network_security_group", _ocid),
    "Instance": ("oci_core_instance", _ocid), "Volume": ("oci_core_volume", _ocid),
    "AutonomousDatabase": ("oci_database_autonomous_database", _ocid),
    "MysqlDbSystem": ("oci_mysql_mysql_db_system", _ocid),
    "Bucket": ("oci_objectstorage_bucket", _ocid),
    "ClustersCluster": ("oci_containerengine_cluster", _ocid),
    "CustomerDnsZone": ("oci_dns_zone", _ocid),
    # Hetzner: the number, see hetzner.import_id
    **{f"hcloud:{ours}": (tf, _hid) for ours, tf in (
        ("server", "hcloud_server"), ("volume", "hcloud_volume"), ("network", "hcloud_network"),
        ("subnet", "hcloud_network_subnet"), ("firewall", "hcloud_firewall"),
        ("load_balancer", "hcloud_load_balancer"),
        ("lb_service", "hcloud_load_balancer_service"),
        ("lb_target", "hcloud_load_balancer_target"),
        ("certificate", "hcloud_managed_certificate"), ("ssh_key", "hcloud_ssh_key"),
        ("floating_ip", "hcloud_floating_ip"), ("primary_ip", "hcloud_primary_ip"),
        ("placement_group", "hcloud_placement_group"),
    )},
    # Proxmox: see _pve and import_id
    **{f"pve:{ours}": (f"proxmox_{tf}", _pve) for ours, tf in (
        ("vm", "virtual_environment_vm"), ("container", "virtual_environment_container"),
        ("vnet", "sdn_vnet"), ("subnet", "sdn_subnet"), ("bridge", "network_linux_bridge"),
        ("security_group", "virtual_environment_cluster_firewall_security_group"),
        ("cluster_firewall", "virtual_environment_firewall_rules"),
        ("vm_firewall", "virtual_environment_firewall_rules"))},
    # VMware: imported by inventory path, see import_id
    "vsphere:vm": ("vsphere_virtual_machine", str),
    "vsphere:portgroup": ("vsphere_distributed_port_group", str),
    # DigitalOcean: see digitalocean.import_id. An uploaded certificate is not here: its private
    # key is never given back.
    **{f"do:{ours}": (f"digitalocean_{tf}", _did) for ours, tf in (
        ("droplet", "droplet"), ("volume", "volume"), ("vpc", "vpc"), ("firewall", "firewall"),
        ("database", "database_cluster"), ("domain", "domain"), ("record", "record"),
        ("load_balancer", "loadbalancer"), ("certificate", "certificate"),
        ("kubernetes", "kubernetes_cluster"), ("ssh_key", "ssh_key"),
        ("reserved_ip", "reserved_ip"),
    )},
    "spaces:bucket": ("digitalocean_spaces_bucket", _did),
    # Cloudflare: see cloudflare.import_id. The free universal certificate is Cloudflare's own and
    # is not here.
    "cf:zone": ("cloudflare_zone", _cfid),
    "cf:record": ("cloudflare_dns_record", _cfid),
    "cf:certificate": ("cloudflare_certificate_pack", _cfid),
    "r2:bucket": ("cloudflare_r2_bucket", _cfid),
}  # fmt: skip

# Arguments a reader wants to see even where the provider would fill them in by itself.
KEEP = {
    "name", "bucket", "identifier", "function_name", "cidr_block", "availability_zone",
    "vpc_id", "subnet_id", "subnet_ids", "instance_type", "ami", "engine", "engine_version",
    "instance_class", "allocated_storage", "size", "type", "role", "runtime", "handler",
    "ingress", "egress", "vpc_security_group_ids", "tags", "assume_role_policy", "policy",
    "key_name", "db_subnet_group_name", "username", "description", "path",
    "subnets", "domain_name",  # a load balancer and a certificate are not valid without them
    # Azure: the arguments a reader expects on the azurerm resources above
    "resource_group_name", "location", "address_space", "sku_name", "sku", "administrator_login",
    "vm_size", "storage_account_type", "account_tier", "account_replication_type", "version",
    "security_rule", "dns_prefix", "redis_version", "os_type",
}  # fmt: skip
# Google: where a resource lives (the provider block names no project) and what it is.
GOOGLE_KEEP = {
    "project", "zone", "machine_type", "network", "subnetwork", "ip_cidr_range",
    "database_version", "dns_name", "metadata", "labels", "source_ranges", "target_tags",
    "auto_create_subnetworks", "initial_node_count",
}  # fmt: skip
# Oracle: where a resource lives (its compartment, the provider block names none) and what it is.
OCI_KEEP = {
    "compartment_id", "display_name", "cidr_blocks", "cidr_block", "dns_label", "vcn_id",
    "availability_domain", "shape", "metadata", "freeform_tags", "size_in_gbs", "vpus_per_gb",
    "db_name", "db_workload", "compute_model", "compute_count", "data_storage_size_in_tbs",
    "mysql_version", "shape_name", "data_storage_size_in_gb", "namespace", "access_type",
    "storage_tier", "versioning", "kubernetes_version", "zone_type", "security_list_ids",
    "route_table_id", "prohibit_public_ip_on_vnic",
}  # fmt: skip
# Hetzner: what each resource is and where it lives.
HCLOUD_KEEP = {
    "name", "labels", "server_type", "image", "location", "ip_range", "network_zone", "type",
    "size", "format", "server_id", "load_balancer_id", "load_balancer_type", "protocol",
    "listen_port", "destination_port", "network_id", "rule", "apply_to", "domain_names",
    "public_key", "assignee_type", "assignee_id", "auto_delete", "home_location",
    "use_private_ip", "label_selector", "ip",
}  # fmt: skip
# DigitalOcean: what each resource is and where it lives.
DO_KEEP = {
    "name", "region", "size", "image", "tags", "vpc_uuid", "private_network_uuid", "ip_range",
    "engine", "version", "node_count", "storage_size_mib", "droplet_ids", "droplet_id",
    "type", "value", "domain", "ttl", "priority", "domains", "public_key", "acl",
    "initial_filesystem_type", "size_unit", "ip_address",
}  # fmt: skip
# Cloudflare: what each resource is and where it lives.
CF_KEEP = {
    "name", "account", "account_id", "zone_id", "type", "content", "ttl", "proxied", "priority",
    "hosts", "certificate_authority", "validation_method", "validity_days", "location",
    "jurisdiction", "storage_class",
}  # fmt: skip
# Never written, also when a plan differs on them: OpenTofu writes both sides of a pair that
# conflict, or a value the provider then refuses (recorded with hashicorp/aws 6.73.0).
DROP = {
    "aws_instance": {"security_groups", "primary_network_interface", "placement_group_id"},
    "aws_subnet": {"availability_zone_id"},
    "aws_db_instance": {"identifier_prefix", "domain_fqdn"},
}
# Arguments that live only in OpenTofu's state, never in the cloud: an import reads them as
# unset, so the first plan updates them, and the provider changes nothing in the cloud for that.
STATE_ONLY = {
    "aws_db_instance": {"apply_immediately", "delete_automated_backups", "skip_final_snapshot",
                        "final_snapshot_identifier"},
    "aws_rds_cluster": {"apply_immediately", "skip_final_snapshot", "final_snapshot_identifier"},
    "aws_lambda_function": {"publish"},
    "vsphere_virtual_machine": {
        "force_power_off", "migrate_wait_timeout", "shutdown_wait_timeout", "poweron_timeout",
        "wait_for_guest_ip_timeout", "wait_for_guest_net_timeout", "wait_for_guest_net_routable",
        "extra_config_reboot_required", "imported", "replace_trigger",
    },
    "proxmox_virtual_environment_vm": {
        "migrate", "purge_on_destroy", "delete_unreferenced_disks_on_destroy", "reboot_after_update",
        "stop_on_destroy", "timeout_clone", "timeout_create", "timeout_migrate", "timeout_reboot",
        "timeout_shutdown_vm", "timeout_start_vm", "timeout_stop_vm",
    },
    "proxmox_virtual_environment_container": {
        "purge_on_destroy", "delete_unreferenced_disks_on_destroy", "timeout_clone",
        "timeout_create", "timeout_delete", "timeout_start", "timeout_update",
    },
}  # fmt: skip
# Values the cloud never gives back: each is a guided question (spec 9.5).
NEVER = {
    "aws_db_instance": "password",
    "aws_rds_cluster": "master_password",
    # Azure never returns a server's admin password
    "azurerm_postgresql_flexible_server": "administrator_password",
    "azurerm_mysql_flexible_server": "administrator_password",
    "azurerm_mssql_server": "administrator_login_password",
    # nor does Oracle a database's admin password
    "oci_database_autonomous_database": "admin_password",
    "oci_mysql_mysql_db_system": "admin_password",
}
# The other side of a value the cloud never gives back: managed by the cloud, nothing to ask.
MANAGED = {"aws_db_instance": "manage_master_user_password",
           "aws_rds_cluster": "manage_master_user_password"}  # fmt: skip
# How another state finds one of these: a `data` lookup and the argument it looks up by.
LOOKUPS = {
    "aws_vpc": ("id", "id"), "aws_subnet": ("id", "id"), "aws_security_group": ("id", "id"),
    "aws_iam_role": ("name", "arn"), "aws_s3_bucket": ("bucket", "arn"),
    "aws_kms_key": ("key_id", "arn"), "aws_lambda_function": ("function_name", "arn"),
    "google_compute_network": ("name", "self_link"),
    "google_compute_subnetwork": ("name", "self_link"),
    "oci_core_vcn": ("vcn_id", "id"), "oci_core_subnet": ("subnet_id", "id"),
}  # fmt: skip
SECRET_NAME = re.compile(
    r"(?i)(pass(word|wd)?|secret|token|api_?key|private_?key|credential|conn(ection)?_?string"
    r"|startup[-_]?script)"
)
# Oracle's instance metadata carries cloud-init as `user_data`: on Oracle only, so AWS keeps its
# own rules for its user_data argument
OCI_SECRET_NAME = re.compile(SECRET_NAME.pattern[:-1] + r"|user_?data)")
_ID = re.compile(r"[a-z]+(-[a-z]+)?-[0-9a-f]{8,}")  # vpc-0a1b..., subnet-..., sg-..., i-...
_EMPTY = re.compile(r'(null|""|0|false|\[\]|\{\})(\s+#.*)?')
_HEAD = re.compile(r'resource "([\w-]+)" "([\w-]+)" \{')
_ATTR = re.compile(r"( *)([\w-]+)\s*=\s*(.*)")
_BLOCK = re.compile(r"( *)([\w-]+) \{")
_HEREDOC = re.compile(r"<<-?([A-Za-z_]+)$")
_PAIR = re.compile(r'(\s*)("?[\w.-]+"?)(\s*=\s*)"((?:[^"\\]|\\.)*)"(,?)')


def differs(change: dict) -> set[str]:
    """The arguments a plan changes, by their top-level name."""
    before, after = change.get("before") or {}, change.get("after") or {}
    unknown = change.get("after_unknown") or {}
    return {
        name
        for name in before.keys() | after.keys()
        if before.get(name) != after.get(name) and unknown.get(name) is not True
    }


def tf_type(type_: str) -> str | None:
    return TYPES[type_][0] if type_ in TYPES else None


def import_id(type_: str, native: str, cells: dict | None = None) -> str:
    if type_ == "Bucket" and (cells or {}).get("path"):
        return cells["path"]  # the oci provider imports a bucket by namespace and name
    if type_.startswith("vsphere:"):
        return (cells or {}).get("path") or native  # the provider imports by inventory path
    if type_ in ("pve:vm", "pve:container", "pve:vm_firewall"):  # by the node it is on now
        number = f"{(cells or {}).get('node')}/{TYPES[type_][1](native)}"
        kind = "container" if native.startswith("lxc/") else "vm"
        return f"{kind}/{number}" if type_ == "pve:vm_firewall" else number
    return TYPES[type_][1](native)


def file_of(type_: str) -> str:
    """One file per category: `networking.tf`, `security_and_identity.tf`."""
    return re.sub(r"[^a-z]+", "_", catalog.category(type_).lower()) + ".tf"


def name_of(text: str, used: set[str]) -> str:
    """A block name from a resource's name: never `__`, which `key_of` reads as a suffix."""
    base = re.sub(r"_+", "_", re.sub(r"[^a-z0-9]", "_", text.lower())).strip("_")[:50] or "r"
    base = base if base[0].isalpha() else f"r_{base}"
    name, number = base, 2
    while name in used:
        name, number = f"{base}_{number}", number + 1
    used.add(name)
    return name


DROPPED = "\x00"  # a line taken out, kept in place so the lines after it keep their index


@dataclass
class Item:
    """One argument as OpenTofu wrote it (all its lines), or a nested block and its items."""

    name: str
    lines: list[str]
    items: "list[Item] | None" = None

    def text(self) -> list[str]:
        if self.items is None:
            return [line for line in self.lines if line != DROPPED]
        head = self.lines[0]
        pad = head[: len(head) - len(head.lstrip())]
        return [head, *(line for item in self.items for line in item.text()), f"{pad}}}"]

    def empty(self) -> bool:
        return self.items is None and len(self.lines) == 1 and bool(_EMPTY.fullmatch(self.value))

    @property
    def value(self) -> str:
        return _ATTR.fullmatch(self.lines[0]).group(3)


def parse(text: str) -> dict[str, list[Item]]:
    """`plan -generate-config-out` text to address and items. Its layout is OpenTofu's own:
    two spaces a level, a value that goes on closes at its own indent."""
    lines, out, i = text.splitlines(), {}, 0
    while i < len(lines):
        head = _HEAD.fullmatch(lines[i])
        if head:
            out[f"{head.group(1)}.{head.group(2)}"], i = _items(lines, i + 1, 2)
        i += 1
    return out


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _items(lines: list[str], i: int, indent: int) -> tuple[list[Item], int]:
    items = []
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if _indent(line) < indent:
            return items, i  # the block's closing brace
        nested = _BLOCK.fullmatch(line)
        if nested:
            inner, i = _items(lines, i + 1, indent + 2)
            items.append(Item(nested.group(2), [line], inner))
            i += 1
            continue
        attr = _ATTR.fullmatch(line)
        if attr is None:
            name = line.split("=")[0].strip()[:40]  # never the value: it can be a secret
            raise ValueError(f"OpenTofu wrote a line OmniKrux can't read: {name}")
        start, i = i, i + 1
        heredoc = _HEREDOC.search(attr.group(3))
        if heredoc:
            while i < len(lines) and lines[i].strip() != heredoc.group(1):
                i += 1
            i += 1
        else:
            while (
                i < len(lines)
                and lines[i].strip()
                and (
                    _indent(lines[i]) > indent
                    or _indent(lines[i]) == indent
                    and lines[i].lstrip()[0] in "]})"
                )
            ):
                i += 1
        items.append(Item(attr.group(2), lines[start:i]))
    return items, i


def schema_of(shown: dict, types: set[str]) -> dict[str, dict]:
    """`tofu providers schema -json` cut to the flags this reads, for `types`."""
    found = {}
    for provider in (shown.get("provider_schemas") or {}).values():
        for name, entry in (provider.get("resource_schemas") or {}).items():
            if name in types:
                found[name] = _flags(entry.get("block") or {})
    return found


def _flags(schema: dict) -> dict:
    return {
        "attributes": {
            name: {k: True for k in ("required", "optional", "computed") if a.get(k)}
            for name, a in (schema.get("attributes") or {}).items()
        },
        "block_types": {
            name: {"min_items": b.get("min_items", 0), "block": _flags(b.get("block") or {})}
            for name, b in (schema.get("block_types") or {}).items()
        },
    }


PVE_KEEP = {
    "description", "on_boot", "started", "start_on_boot", "vm_id", "alias", "address", "gateway",
    "ports", "enabled", "unprivileged", "node_name",
}  # fmt: skip


VSPHERE_KEEP = {
    "num_cpus", "memory", "guest_id", "firmware", "folder", "scsi_type", "resource_pool_id",
    "datastore_id", "vlan_id", "distributed_virtual_switch_uuid", "label", "size", "unit_number",
    "thin_provisioned", "adapter_type",
}  # fmt: skip


def least(type_: str, items: list[Item], schema: dict, region: str) -> list[Item]:
    """The least code: what the provider needs and a reader wants. A plan says what else."""
    attrs, blocks = schema.get("attributes", {}), schema.get("block_types", {})
    keep = KEEP | GOOGLE_KEEP if type_.startswith("google_") else KEEP
    keep = keep | OCI_KEEP if type_.startswith("oci_") else keep
    keep = keep | HCLOUD_KEEP if type_.startswith("hcloud_") else keep
    keep = keep | DO_KEEP if type_.startswith("digitalocean_") else keep
    keep = keep | CF_KEEP if type_.startswith("cloudflare_") else keep
    keep = keep | PVE_KEEP if type_.startswith("proxmox_") else keep
    keep = keep | VSPHERE_KEEP if type_.startswith("vsphere_") else keep
    out = []
    for item in items:
        if item.name in DROP.get(type_, ()):
            continue
        if item.items is not None:
            if blocks.get(item.name, {}).get("min_items"):
                out.append(full(type_, item, blocks[item.name]["block"]))
        elif attrs.get(item.name, {}).get("required"):
            out.append(item)
        elif item.name == "region":
            if item.value != quote(region):
                out.append(item)  # 6.x: a resource outside the provider's region says where
        elif item.name in keep and not item.empty():
            out.append(item)
    return copy.deepcopy(out)


def full(type_: str, item: Item, schema: dict) -> Item:
    """An argument to put back as OpenTofu read it; a nested block without its empty values."""
    if item.items is None:
        return item
    attrs, blocks = schema.get("attributes", {}), schema.get("block_types", {})
    inner = []
    for one in item.items:
        if one.name in DROP.get(type_, ()):
            continue
        if one.items is not None:
            inner.append(full(type_, one, blocks.get(one.name, {}).get("block", {})))
        elif not one.empty() or attrs.get(one.name, {}).get("required"):
            inner.append(one)
    return Item(item.name, item.lines, inner)


@dataclass
class Found:
    """A secret in generated code: where it is and how to name its variable. Never stored."""

    path: str  # what `ignore_changes` names: `environment[0].variables["DB_PASSWORD"]`
    label: str  # what the question shows: `environment.variables.DB_PASSWORD`
    value: str
    line: tuple[Item, int] | None  # the line it sits on; None when it can't be moved out


def secrets(items: list[Item], tf: str = "") -> list[Found]:
    """Values named like a secret, and every other line that holds one of their values. `tf`
    is the resource type, for the names one provider adds."""
    # `user_data` is cloud-init, which can hold anything
    named = (
        OCI_SECRET_NAME
        if tf.startswith(
            ("oci_", "hcloud_", "digitalocean_", "cloudflare_", "proxmox_", "vsphere_")
        )
        else SECRET_NAME
    )
    oracle = tf.startswith("oci_")

    def secret(top: str, key: str) -> bool:
        # an Oracle instance's metadata values are all hidden at scan, but its SSH keys and OKE's
        if oracle and top in ("metadata", "extended_metadata") and key != top:
            return key != "ssh_authorized_keys" and not key.startswith("oke-")
        return bool(named.search(key))

    spots: list[tuple[str, str, Item, int, str, str]] = []  # path, label, item, line, key, value
    texts: list[Found] = []  # a heredoc named like a secret: its whole text, never moveable

    def walk(items: list[Item], path: str, label: str) -> None:
        for item in items:
            here = f"{path}.{item.name}" if path else item.name
            shown = f"{label}.{item.name}" if label else item.name
            if item.items is not None:
                walk(item.items, f"{here}[0]", shown)
                continue
            if not item.lines:  # a secret line already taken out
                continue
            heredoc = bool(_HEREDOC.search(item.value))  # its lines are text, not arguments
            closer, text, key = None, [], ""
            for index, line in enumerate(item.lines):
                opened = _HEREDOC.search(line.rstrip())
                if closer is None and opened and (index == 0 or not heredoc):
                    closer, text = opened.group(1), []
                    key = item.name if index == 0 else line.partition("=")[0].strip().strip('"')
                elif closer is not None and line.strip() == closer:
                    if secret(item.name, key) and "".join(text).strip():
                        place = (
                            (here, shown)
                            if key == item.name
                            else (f'{here}["{key}"]', f"{shown}.{key}")
                        )
                        texts.append(Found(*place, "\n".join(text), None))
                    closer = None
                elif closer is not None:
                    text.append(line)
                    spots.append((here, shown, item, index, "", line))
                    continue
                pair = None if heredoc else _PAIR.fullmatch(line)
                if index == 0 and pair:
                    spots.append((here, shown, item, 0, item.name, pair.group(4)))
                elif pair and index > 0:
                    key = pair.group(2).strip('"')
                    spots.append((f'{here}["{key}"]', f"{shown}.{key}", item, index, key,
                                  pair.group(4)))  # fmt: skip
                else:
                    spots.append((here, shown, item, index, "", line))

    walk(items, "", "")
    values = {v for _, _, item, _, key, v in spots if key and v and secret(item.name, key)}
    found = []
    for path, label, item, index, key, value in spots:
        held = [v for v in values if v in value]
        if not held:
            continue
        moveable = bool(key) and (index > 0 or len(item.lines) == 1)
        found.append(Found(path, label, held[0] if not key else value,
                           (item, index) if moveable else None))  # fmt: skip
    return found + texts


def unquote(text: str) -> str:
    """A quoted value as OpenTofu wrote it, back to the plain string."""
    return json.loads(f'"{text}"').replace("$${", "${").replace("%%{", "%{")


def to_variable(found: Found, variable: str) -> None:
    """The secret's line names a variable instead of holding the value."""
    item, index = found.line
    pair = _PAIR.fullmatch(item.lines[index])
    item.lines[index] = (
        f"{pair.group(1)}{pair.group(2)}{pair.group(3)}var.{variable}{pair.group(5)}"
    )


def drop_line(found: Found) -> None:
    item, index = found.line
    if index == 0:
        item.lines.clear()
    else:
        item.lines[index] = DROPPED


def references(items: list[Item], refs: dict[str, str]) -> list[Item]:
    """Each id or ARN of another resource becomes the expression that names it."""
    if not refs:
        return items
    pattern = re.compile("|".join(re.escape(quote(k)) for k in sorted(refs, key=len, reverse=True)))
    expressions = {quote(k): v for k, v in refs.items()}

    def swap(item: Item) -> Item:
        lines = [pattern.sub(lambda m: expressions[m.group(0)], line) for line in item.lines]
        inner = [swap(i) for i in item.items] if item.items is not None else None
        return Item(item.name, lines, inner)

    return [swap(item) for item in items]


def referable(tf: str, address: str, import_id: str, native: str) -> dict[str, str]:
    """The literals another resource may hold for this one, and what to write instead."""
    out = {}
    if _ID.fullmatch(import_id):
        out[import_id] = f"{address}.id"
    if native.startswith("arn:") and tf in ARNS:
        out[native.removesuffix(":*")] = f"{address}.arn"
    if tf.startswith("google_") and import_id.startswith("projects/"):  # never a bare name
        out[import_id] = f"{address}.id"
        if tf.startswith("google_compute_"):  # what a compute resource names another by
            out[f"{gcp.API}/{import_id}"] = f"{address}.self_link"
    if import_id.startswith("ocid1."):  # an Oracle resource names another by its OCID
        out[import_id] = f"{address}.id"
    return out


ARNS = {"aws_iam_role", "aws_iam_policy", "aws_iam_user", "aws_lambda_function", "aws_s3_bucket",
        "aws_kms_key", "aws_sns_topic", "aws_secretsmanager_secret", "aws_db_instance",
        "aws_rds_cluster", "aws_dynamodb_table", "aws_ecr_repository", "aws_lb",
        "aws_acm_certificate", "aws_eks_cluster", "aws_cloudwatch_log_group"}  # fmt: skip


def lookup_name(tf: str, import_id: str) -> str:
    """The same name every run, so lookups.tf keeps it. A Google path is long and its subnets are
    often all named `default`: its own name plus a hash of the whole path."""
    if tf.startswith("google_"):
        return name_of(f"{import_id.rsplit('/', 1)[-1][:40]}_{zlib.crc32(import_id.encode()):08x}",
                       set())  # fmt: skip
    if tf.startswith("oci_"):  # OCIDs share a long prefix: the kind plus a hash of the whole id
        return name_of(f"{tf.removeprefix('oci_core_')}_{zlib.crc32(import_id.encode()):08x}",
                       set())  # fmt: skip
    return name_of(import_id, set())


def lookup(tf: str, name: str, import_id: str, native: str) -> tuple[str, dict[str, str]] | None:
    """A resource of another state: its `data` block and the literals it stands for."""
    if tf not in LOOKUPS:
        return None
    argument, attribute = LOOKUPS[tf]
    if tf.startswith(
        "google_"
    ):  # projects/<p>/global/networks/<n>, .../regions/<r>/subnetworks/<n>
        parts = import_id.split("/")
        if len(parts) < 5 or parts[0] != "projects":
            return None
        named = {"name": parts[-1], "project": parts[1]}
        if parts[2] == "regions":
            named["region"] = parts[3]
        return block(f'data "{tf}" "{name}"', named), {
            import_id: f"data.{tf}.{name}.id",
            f"{gcp.API}/{import_id}": f"data.{tf}.{name}.self_link",
        }
    text = block(f'data "{tf}" "{name}"', {argument: import_id})
    ours = _ID.fullmatch(import_id) or import_id.startswith("ocid1.")
    found = {import_id: f"data.{tf}.{name}.id"} if ours else {}
    if attribute == "arn" and native.startswith("arn:"):
        found[native] = f"data.{tf}.{name}.arn"
    return text, found


@dataclass(eq=False)  # a dict key by identity: one piece per resource
class Piece:
    """One resource on its way into code."""

    resource_id: str
    type: str  # ours
    tf: str
    name: str
    import_id: str
    region: str
    generated: list[Item] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)  # `ignore_changes`, each an exception
    reasons: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # whole lines added by a fix rule

    @property
    def address(self) -> str:
        return f"{self.tf}.{self.name}"

    def text(self) -> str:
        lines = [line for item in self.items for line in item.text()] + self.extra
        if self.ignore:
            lines += ["  lifecycle {", f"    ignore_changes = [{', '.join(self.ignore)}]", "  }"]
        return "\n".join([f'resource "{self.tf}" "{self.name}" {{', *lines, "}"]) + "\n"

    def put_back(self, names: set[str], schema: dict) -> set[str]:
        """Adds what OpenTofu read for `names`; answers the names it could not."""
        have = {item.name for item in self.items}
        missed = set()
        for name in sorted(names - have):
            found = [i for i in self.generated if i.name == name]  # a block can repeat
            if not found or name in DROP.get(self.tf, ()):
                missed.add(name)
                continue
            block_schema = schema.get("block_types", {}).get(name, {}).get("block", {})
            self.items += [copy.deepcopy(full(self.tf, i, block_schema)) for i in found]
        return missed


def fix(piece: Piece) -> None:
    """Fix rules that are more than keep or drop."""
    # Proxmox masks a cloud-init password, so no code can say it: leave the sign-in as it is
    if piece.tf.startswith("proxmox_") and any(
        child.name == "user_account"
        for item in piece.generated
        if item.name == "initialization"
        for child in item.items or []
    ):
        piece.ignore.append("initialization[0].user_account")
        piece.reasons.append(
            "The cloud-init user and password stay as they are: Proxmox doesn't give them out."
        )
    if piece.tf == "aws_lambda_function":
        values = {item.name: item for item in piece.generated}
        package = values.get("package_type")
        if package is None or package.value == quote("Zip"):
            # the cloud never gives out the code package: name a file, keep what runs now
            piece.extra.append(f"  filename = {quote('function.zip')}")
            piece.ignore.append("filename")
            piece.reasons.append(
                "The function's code package stays as it is in the cloud: AWS doesn't give it out."
            )


def providers(provider: str, region: str, endpoints) -> str:
    """`main.tf`'s head: the one provider of this state, pinned. A state is one provider.
    `scope` (the subscription id) comes from the import ids at plan time, so the block omits it."""
    if provider == "azure":
        settings = azure.provider(region, None)
        settings.pop("subscription_id", None)  # not known here; ARM_SUBSCRIPTION_ID carries it
        if endpoints is not None:
            settings |= azure.local(endpoints, None)
            settings.pop("subscription_id", None)
        required = {"required_providers": [
            {"azurerm": {"source": azure.SOURCE, "version": azure.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "azurerm"', settings)
    if provider == "gcp":
        settings = gcp.provider(region, None)
        settings.pop("project", None)  # each resource names its own project
        required = {"required_providers": [
            {"google": {"source": gcp.SOURCE, "version": gcp.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "google"', settings)
    if provider == "oci":  # each resource names its own compartment
        required = {"required_providers": [{"oci": {"source": oci.SOURCE, "version": oci.VERSION}}]}
        return (
            block("terraform", required)
            + "\n"
            + block('provider "oci"', oci.provider(region, None))
        )
    if provider == "hetzner":
        required = {"required_providers": [
            {"hcloud": {"source": hetzner.SOURCE, "version": hetzner.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "hcloud"', {})
    if provider == "digitalocean":
        required = {"required_providers": [
            {"digitalocean": {"source": digitalocean.SOURCE,
                              "version": digitalocean.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "digitalocean"', {})
    if provider == "cloudflare":
        required = {"required_providers": [
            {"cloudflare": {"source": cloudflare.SOURCE, "version": cloudflare.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "cloudflare"', {})
    if provider == "proxmox":
        required = {"required_providers": [
            {"proxmox": {"source": proxmox.SOURCE, "version": proxmox.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "proxmox"', {})
    if provider == "vsphere":
        required = {"required_providers": [
            {"vsphere": {"source": vsphere.SOURCE, "version": vsphere.VERSION}}]}  # fmt: skip
        return block("terraform", required) + "\n" + block('provider "vsphere"', {})
    settings = aws.provider(region, None)
    if endpoints is not None:
        settings |= aws.local(endpoints, settings["region"])
    required = {"required_providers": [{"aws": {"source": aws.SOURCE, "version": aws.VERSION}}]}
    return block("terraform", required) + "\n" + block('provider "aws"', settings)


def import_block(piece: Piece, region: str) -> str:
    """`id@region` is how aws 6.x imports a resource outside the provider's region. Azure imports
    by the full ARM path (it starts with `/`), Google by its `projects/...` path and Oracle by the
    OCID (or a bucket's path), which already name the place, so no suffix."""
    wanted = piece.import_id
    named = wanted.startswith("/") or piece.tf.startswith(
        ("google_", "oci_", "hcloud_", "digitalocean_", "cloudflare_", "proxmox_", "vsphere_")
    )
    if piece.region and piece.region not in (region, "global") and not named:
        wanted += f"@{piece.region}"
    return f"import {{\n  to = {piece.address}\n  id = {quote(wanted)}\n}}\n"
