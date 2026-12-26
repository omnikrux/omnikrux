"""The grade: plain rules over what the last scan stored (no cloud call), a score per account,
state and resource, and the findings a person can dismiss. A rule whose input the scan did not
read is not checked, never passed; grading runs at the end of each scan and never fails it."""

import asyncio
import ipaddress
import logging
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import and_, bindparam, delete, or_, select, update

from omnikrux.audit.store import SYSTEM_ACTOR, AppAuditEntry, AuditUnavailable, actor_of
from omnikrux.infra import code_edit, rules
from omnikrux.infra.environments import begin, finish, label, plan_out
from omnikrux.infra.models import (
    Account,
    Coverage,
    Environment,
    Finding,
    Grade,
    Properties,
    Resource,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.providers import gcp
from omnikrux.infra.providers.base import pick
from omnikrux.infra.routes import Session, fail, iso, view
from omnikrux.security.identity import identity_of, scopes

log = logging.getLogger(__name__)

CATEGORIES = ("security", "reliability", "cost", "tidiness")
SEVERITIES = ("high", "medium", "low")
WEIGHT = {"high": 10, "medium": 4, "low": 1}
OLD_DAYS = 90
NOT_READ = "Not read in the last scan: its read failed, so the copy is older."


class Seen:
    """One stored resource as the rules read it: the row and its redacted document (for Azure,
    the resource's `properties`)."""

    def __init__(self, r: Resource, doc: dict | None, now: datetime) -> None:
        self.r, self.doc, self.now = r, doc, now
        self.read = doc is not None
        self.p = (doc or {}).get("properties") or {} if r.provider == "azure" else doc or {}

    def get(self, path: str):
        return pick(self.p, path) if self.read else None

    def look(self, code: str) -> bool:
        return f" {code} " in self.r.looks

    def older(self, days: int) -> bool | None:
        made = utc(self.r.created_at)
        return None if made is None else made < self.now - timedelta(days=days)

    @property
    def prod(self) -> bool:
        return rules.protected(self.r.environment or "")


def off(value) -> bool | None:
    """Fires when a setting the scan read is False; not checked when the scan did not read it."""
    return None if value is None else value is False


def on(value) -> bool | None:
    return None if value is None else value is True


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    category: str
    severity: str
    providers: tuple[str, ...]
    types: tuple[str, ...]  # lower-case resource types; empty: every resource with a kind
    service: str  # the AWS read it needs, as coverage names it; "" any (Azure reads one graph)
    why: str
    fix: str
    fires: Callable[[Seen], bool | None]  # True fires, False passes, None not checked
    when: Callable[[Seen], bool] = lambda s: True  # whether the rule applies at all
    unread: str = "The scan did not read the setting this rule needs."


def _all_ports(s: Seen) -> bool | None:
    if not s.read:
        return None
    if s.r.provider == "aws":
        perms = s.p.get("IpPermissions") or []
        return any(
            p.get("IpProtocol") == "-1"
            and (any(r.get("CidrIp") == "0.0.0.0/0" for r in p.get("IpRanges") or [])
                 or any(r.get("CidrIpv6") == "::/0" for r in p.get("Ipv6Ranges") or []))
            for p in perms
        )  # fmt: skip
    if s.r.provider == "gcp":  # a disabled or egress rule lets nothing in
        return (not s.p.get("disabled") and s.p.get("direction", "INGRESS") == "INGRESS"
                and bool({"0.0.0.0/0", "::/0"} & set(s.p.get("sourceRanges") or []))
                and any(str(r.get("IPProtocol")).lower() == "all"
                        or str(r.get("IPProtocol")).lower() == "tcp" and not r.get("ports")
                        for r in s.p.get("allowed") or []))  # fmt: skip
    if s.r.provider == "hetzner":
        return any(r.get("direction") == "in" and r.get("protocol") in ("tcp", "udp")
                   and str(r.get("port") or "any") in ("any", "1-65535")
                   and bool({"0.0.0.0/0", "::/0"} & set(r.get("source_ips") or []))
                   for r in s.p.get("rules") or [])  # fmt: skip
    if s.r.provider == "digitalocean":
        return any(r.get("protocol") in ("tcp", "udp")
                   and str(r.get("ports") or "all") in ("all", "0", "1-65535")
                   and bool({"0.0.0.0/0", "::/0"} & set((r.get("sources") or {}).get("addresses") or []))
                   for r in s.p.get("inbound_rules") or [])  # fmt: skip
    if s.r.provider == "oci":
        return any(r.get("source") in ("0.0.0.0/0", "::/0")
                   and (str(r.get("protocol")) == "all"
                        or str(r.get("protocol")) == "6" and not pick(r, "tcpOptions.destinationPortRange"))
                   for r in s.p.get("ingressSecurityRules") or [])  # fmt: skip
    first = (
        None  # the first inbound rule by priority that speaks for the whole internet and all ports
    )
    for rule in sorted(
        s.p.get("securityRules") or [], key=lambda x: pick(x, "properties.priority") or 0
    ):
        p = rule.get("properties") or {}
        # one value and a list of them are two different fields; UDP alone is not "all ports"
        sources = p.get("sourceAddressPrefixes") or [p.get("sourceAddressPrefix")]
        ports = p.get("destinationPortRanges") or [p.get("destinationPortRange")]
        if (str(p.get("direction", "")).lower() == "inbound"
                and str(p.get("protocol") or "*").lower() in ("tcp", "*")
                and {str(x).lower() for x in sources} & {"*", "internet", "0.0.0.0/0", "::/0"}
                and {str(x) for x in ports} & {"*", "0-65535", "1-65535"}):  # fmt: skip
            first = str(p.get("access", "")).lower()
            break
    return first == "allow"


def _api_open(s: Seen) -> bool | None:
    if s.r.provider == "aws":
        public = s.get("resourcesVpcConfig.endpointPublicAccess")
        if public is None:
            return None
        return public is True and "0.0.0.0/0" in (
            s.get("resourcesVpcConfig.publicAccessCidrs") or []
        )
    if not s.read:
        return None
    if s.r.provider == "gcp":
        if s.get("privateClusterConfig.enablePrivateEndpoint") is True:
            return False
        blocks = [
            b.get("cidrBlock") for b in s.get("masterAuthorizedNetworksConfig.cidrBlocks") or []
        ]
        return s.get("masterAuthorizedNetworksConfig.enabled") is not True or "0.0.0.0/0" in blocks
    if s.r.provider == "oci":  # a network security group on the endpoint limits who reaches it
        public = s.get("endpointConfig.isPublicIpEnabled") or s.get("endpoints.publicEndpoint")
        return bool(public) and not s.get("endpointConfig.nsgIds")
    private = s.get("apiServerAccessProfile.enablePrivateCluster") is True
    return not private and not s.get("apiServerAccessProfile.authorizedIPRanges")


def _http_listener(s: Seen) -> bool | None:
    if not s.read:
        return None
    if s.get("Type") != "application":
        return False  # network balancers speak TCP; TLS there is the app's own
    listeners = s.get("Listeners")
    if not listeners:  # none, or the listener read was refused: we can't tell which
        return None
    return any(
        x.get("Protocol") == "HTTP"
        and not any(a.get("Type") == "redirect" for a in x.get("DefaultActions") or [])
        for x in listeners
    )


# shortcut: kept by hand from the AWS Lambda deprecation list, add runtimes as AWS retires them
OLD_RUNTIMES = {
    "python2.7", "python3.6", "python3.7", "python3.8", "python3.9", "nodejs", "nodejs4.3",
    "nodejs6.10", "nodejs8.10", "nodejs10.x", "nodejs12.x", "nodejs14.x", "nodejs16.x",
    "nodejs18.x", "ruby2.5", "ruby2.7", "ruby3.2", "java8", "dotnetcore1.0", "dotnetcore2.0",
    "dotnetcore2.1", "dotnetcore3.1", "dotnet5.0", "dotnet6", "dotnet7", "go1.x", "provided",
}  # fmt: skip


def _idle_ip(s: Seen) -> bool | None:
    if s.r.provider in ("aws", "hetzner", "digitalocean"):
        return None if s.r.state is None else s.r.state == "unattached"
    if not s.read:
        return None
    if s.r.provider == "gcp":  # an unused internal address is free
        return s.get("status") == "RESERVED" and s.get("addressType") in (None, "EXTERNAL")
    return not s.get("ipConfiguration") and not s.get("natGateway")


def _eks_logs(s: Seen) -> bool | None:
    logging_ = s.get("logging.clusterLogging")
    if logging_ is None:
        return None
    return not any(x.get("enabled") and x.get("types") for x in logging_)


def _cache_encryption(s: Seen) -> bool | None:
    rest, transit = s.get("AtRestEncryptionEnabled"), s.get("TransitEncryptionEnabled")
    if rest is None and transit is None:
        return None
    return rest is False or transit is False


def _flex_ha(s: Seen) -> bool | None:
    mode = s.get("highAvailability.mode")
    return None if mode is None else mode == "Disabled"


def _db_public(s: Seen) -> bool | None:
    access = s.get("network.publicNetworkAccess") or s.get("publicNetworkAccess")
    return None if access is None else access == "Enabled"


def _short_backups(s: Seen) -> bool | None:
    days = s.get("backup.backupRetentionDays")
    return None if days is None else days < 7


def _sql_open(s: Seen) -> bool | None:
    if s.get("settings.ipConfiguration.ipv4Enabled") is None:
        return None
    nets = s.get("settings.ipConfiguration.authorizedNetworks") or []
    return s.get("settings.ipConfiguration.ipv4Enabled") is True and any(
        n.get("value") in ("0.0.0.0/0", "::/0") for n in nets
    )


def _sql_plain(s: Seen) -> bool | None:
    mode = s.get("settings.ipConfiguration.sslMode")
    if mode:
        return mode == "ALLOW_UNENCRYPTED_AND_ENCRYPTED"
    return off(s.get("settings.ipConfiguration.requireSsl"))


def _default_account(s: Seen) -> bool | None:
    if not s.read:
        return None
    return any(str(a.get("email", "")).endswith("-compute@developer.gserviceaccount.com")
               and "https://www.googleapis.com/auth/cloud-platform" in (a.get("scopes") or [])
               for a in s.get("serviceAccounts") or [])  # fmt: skip


def _serial_port(s: Seen) -> bool | None:
    if not s.read:
        return None
    return any(i.get("key") == "serial-port-enable" and str(i.get("value")).lower() in ("true", "1")
               for i in s.get("metadata.items") or [])  # fmt: skip


def _auto_upgrade_off(s: Seen) -> bool | None:
    pools = s.get("nodePools")
    return None if not pools else any(pick(p, "management.autoUpgrade") is not True for p in pools)


def _oci_ha(s: Seen) -> bool | None:
    if s.r.type == "DbSystem":
        nodes = s.get("nodeCount")
        return None if nodes is None else nodes < 2
    return off(s.get("isHighlyAvailable"))


def _unset(path: str) -> Callable[[Seen], bool | None]:
    """Fires when a read document leaves a switch off: the API leaves a false one out."""
    return lambda s: None if not s.read else s.get(path) is not True


VM = "microsoft.compute/virtualmachines"
NSG = "microsoft.network/networksecuritygroups"
STORAGE = "microsoft.storage/storageaccounts"
FLEX = ("microsoft.dbforpostgresql/flexibleservers", "microsoft.dbformysql/flexibleservers")
BOTH = ("aws", "azure")
ALL = ("aws", "azure", "gcp", "oci")
EVERY = (*ALL, "hetzner", "digitalocean")  # rules every cloud has a resource for
G = gcp.C
GBUCKET = "storage.googleapis.com/Bucket"
NO_LABELS = {"cf:zone", "cf:record", "cf:certificate", "cf:universal_certificate", "r2:bucket",
             gcp.FIREWALL, gcp.NETWORK, gcp.SUBNET, G + "SslCertificate", "hcloud:subnet",
             "do:vpc", "do:domain", "do:record", "do:certificate", "do:uploaded_certificate",
             "do:load_balancer", "do:firewall", "spaces:bucket"}  # fmt: skip


def _tidy(s: Seen) -> bool:
    return s.r.kind is not None and s.r.ownership != "cloud_made" and s.r.type not in NO_LABELS


RULES: dict[str, Rule] = {r.id: r for r in (
    # Read by the overview's needs-a-look too (rules.looks): one rule, two places.
    Rule("open-admin-ports", "Admin ports open to the internet", "security", "high", EVERY,
         ("ec2:security-group", NSG, gcp.FIREWALL, "SecurityList", "hcloud:firewall", "do:firewall"), "ec2",
         "SSH, RDP or a database port answers anyone on the internet; scanners try these ports all day.",
         "Allow these ports only from your own addresses or a VPN, or reach the machines through a bastion.",
         lambda s: s.look("open_admin_ports") if "open_ports" in s.r.facts else None),
    Rule("all-ports-open", "Every port open to the internet", "security", "high", EVERY,
         ("ec2:security-group", NSG, gcp.FIREWALL, "SecurityList", "hcloud:firewall", "do:firewall"), "ec2",
         "Inbound traffic on every port is allowed from anywhere, so any service listening is exposed.",
         "Replace the allow-all rule with rules for the ports the service really needs.",
         _all_ports),
    Rule("public-storage", "Storage open to the internet", "security", "high",
         (*ALL, "digitalocean", "cloudflare"),
         ("s3:bucket", STORAGE, GBUCKET, "Bucket", "spaces:bucket", "r2:bucket"), "s3",
         "What is in it can be read without signing in (on Azure: any container in it can be made public).",
         "Block public access (Block Public Access on AWS, blob public access off on Azure, public access "
         "prevention on Google Cloud, No public access on OCI, a private ACL on Spaces, no public or custom "
         "domain on R2), then share through signed links.",
         lambda s: None if not isinstance(s.r.facts.get("public"), bool) else s.r.facts["public"],
         unread="Open the bucket to read its access; the grade counts it from the next scan. "
                "If it still says this, the cloud did not say either way."),
    Rule("unattached-disk", "Disk attached to nothing", "cost", "medium", EVERY,
         ("ec2:volume", "microsoft.compute/disks", gcp.DISK, "Volume", "BootVolume", "hcloud:volume", "do:volume"), "ec2",
         "A disk nobody uses still costs its full size every month.",
         "Snapshot it if the data matters, then delete the disk.",
         lambda s: None if s.r.state is None else s.look("unattached_disks")),
    Rule("stopped-vm-disks", "Stopped VM still holds disks", "cost", "low", ALL,
         ("ec2:instance", VM, gcp.VM, "Instance"), "ec2",
         "A stopped VM costs nothing to run but its disks are still billed.",
         "Delete the VM and its disks if it is no longer needed, or keep a snapshot instead.",
         lambda s: None if s.r.state is None else s.look("stopped_vms")),
    Rule("cert-expiring", "Certificate expires within 30 days", "reliability", "high",
         ("aws", "azure", "gcp", "hetzner", "digitalocean", "cloudflare"),
         ("cf:certificate", "do:certificate", "do:uploaded_certificate", "hcloud:certificate", "hcloud:uploaded_certificate", "acm:certificate", "microsoft.web/certificates", "microsoft.keyvault/vaults/certificates",
          "certificatemanager.googleapis.com/Certificate", G + "SslCertificate"),
         "acm",
         "When it expires, browsers and clients refuse the connection.",
         "Renew the certificate, or turn on automatic renewal and check its validation still works.",
         lambda s: s.look("certs_expiring") if s.r.facts.get("expires") else None,
         unread="The certificate's expiry date was not in the scan."),
    Rule("dnssec-off", "DNS zone without DNSSEC", "security", "medium", ("cloudflare",),
         ("cf:zone",), "",
         "Without DNSSEC a resolver cannot tell your real answers from forged ones, so visitors can be "
         "sent to a lookalike site.",
         "Turn on DNSSEC for the zone, then add the DS record Cloudflare shows to your registrar.",
         lambda s: None if s.r.facts.get("dnssec") is None else s.r.facts["dnssec"] == "disabled",
         unread="The token could not read the zone's DNSSEC state (it needs DNS Read)."),
    Rule("kubernetes-api-open", "Kubernetes API open to the whole internet", "security", "high", ALL,
         ("eks:cluster", "microsoft.containerservice/managedclusters", gcp.GKE, "ClustersCluster"), "eks",
         "The cluster's control plane answers anyone; a leaked token or a flaw is one step from your workloads.",
         "Limit the API to your own address ranges, or make the endpoint private.",
         _api_open),
    Rule("no-owner-tag", "No owner tag", "tidiness", "low", EVERY, (), "",
         "Nobody can tell who to ask before changing or deleting it.",
         "Add an owner (or team) tag.",
         lambda s: s.look("no_owner"), _tidy),
    Rule("no-service-tag", "No usable service tag", "tidiness", "low", EVERY, (), "",
         "It can't be grouped with the service it belongs to, so it is hard to keep as code.",
         "Add a service (or app) tag with its name. Unknown, none, tbd and n/a do not count.",
         lambda s: s.r.service is None, _tidy),
    Rule("no-env-tag", "No environment tag", "tidiness", "low", EVERY, (), "",
         "Nobody can tell whether it is production, so it is easy to change the wrong thing.",
         "Add an env tag such as dev, staging or prod.",
         lambda s: s.r.environment is None, _tidy),
    Rule("old-snapshot", "Snapshot older than 90 days", "cost", "low", EVERY,
         ("ec2:snapshot", "microsoft.compute/snapshots", G + "Snapshot", "VolumeBackup",
          "BootVolumeBackup", "hcloud:image", "do:snapshot"), "ec2",
         "Old snapshots are rarely restored but are billed every month.",
         "Delete it, or keep old copies with a backup plan that expires them.",
         lambda s: s.older(OLD_DAYS), unread="The snapshot's creation time was not in the scan."),
    Rule("idle-ip", "Public IP address attached to nothing", "cost", "low",
         ("aws", "azure", "gcp", "hetzner", "digitalocean"),
         ("ec2:elastic-ip", "microsoft.network/publicipaddresses", G + "Address",
          "hcloud:floating_ip", "hcloud:primary_ip", "do:reserved_ip"), "ec2",
         "A reserved public address that is not in use is billed by the hour.",
         "Release the address if nothing needs it.",
         _idle_ip),
    # AWS
    Rule("aws-rds-public", "Database reachable from the internet", "security", "high", ("aws",),
         ("rds:db",), "rds",
         "The database has a public address, so its port faces the internet.",
         "Turn off Publicly accessible and reach it from inside the VPC.",
         lambda s: on(s.get("PubliclyAccessible"))),
    Rule("aws-rds-unencrypted", "Database storage not encrypted", "security", "medium", ("aws",),
         ("rds:db", "rds:cluster"), "rds",
         "Its disks and snapshots hold the data in the clear.",
         "Restore an encrypted copy from a snapshot and switch to it.",
         lambda s: off(s.get("StorageEncrypted"))),
    Rule("aws-rds-no-backups", "Database backups turned off", "reliability", "high", ("aws",),
         ("rds:db", "rds:cluster"), "rds",
         "Without automated backups a mistake or a failure can't be undone.",
         "Set a backup retention of at least 7 days.",
         lambda s: None if s.get("BackupRetentionPeriod") is None else s.get("BackupRetentionPeriod") == 0),
    Rule("aws-rds-single-az", "Production database in one zone", "reliability", "medium", ("aws",),
         ("rds:db",), "rds",
         "If its zone fails, production waits for a restore.",
         "Turn on Multi-AZ.",
         lambda s: off(s.get("MultiAZ")), lambda s: s.prod and not s.get("DBClusterIdentifier")),
    Rule("aws-rds-deletion-protection", "Production database can be deleted in one step", "reliability",
         "medium", ("aws",), ("rds:db", "rds:cluster"), "rds",
         "One wrong click or script deletes production data.",
         "Turn on deletion protection.",
         lambda s: off(s.get("DeletionProtection")),
         lambda s: s.prod and (s.r.type == "rds:cluster" or not s.get("DBClusterIdentifier"))),
    Rule("aws-ebs-unencrypted", "Disk not encrypted", "security", "medium", ("aws",),
         ("ec2:volume",), "ec2",
         "Its data and snapshots are stored in the clear.",
         "Copy it to an encrypted volume, and turn on EBS encryption by default.",
         lambda s: off(s.get("Encrypted"))),
    Rule("aws-ebs-gp2", "Disk on the older gp2 type", "cost", "low", ("aws",),
         ("ec2:volume",), "ec2",
         "gp3 costs about 20% less than gp2 for the same size, with better baseline speed.",
         "Change the volume type to gp3; it works online.",
         lambda s: None if s.get("VolumeType") is None else s.get("VolumeType") == "gp2"),
    Rule("aws-snapshot-unencrypted", "Snapshot not encrypted", "security", "medium", ("aws",),
         ("ec2:snapshot",), "ec2",
         "Anyone it is shared with gets the data in the clear.",
         "Copy it with encryption on, then delete the clear copy.",
         lambda s: off(s.get("Encrypted"))),
    Rule("aws-rds-minor-upgrade", "Database skips minor version updates", "security", "low",
         ("aws",), ("rds:db",), "rds",
         "Minor versions carry security fixes; without automatic updates they wait for someone.",
         "Turn on automatic minor version upgrade.",
         lambda s: off(s.get("AutoMinorVersionUpgrade"))),
    Rule("aws-lb-http", "Load balancer serves plain HTTP", "security", "medium", ("aws",),
         ("elasticloadbalancing:loadbalancer",), "elbv2",
         "Traffic on an HTTP listener that does not redirect travels unencrypted.",
         "Make the HTTP listener redirect to HTTPS.",
         _http_listener, unread="The load balancer's listeners could not be read."),
    Rule("aws-lambda-old-runtime", "Function on a retired runtime", "security", "medium", ("aws",),
         ("lambda:function",), "lambda",
         "AWS no longer patches this runtime, and soon blocks updates to it.",
         "Move the function to a supported runtime version.",
         lambda s: None if not s.read else s.get("Runtime") in OLD_RUNTIMES),
    Rule("aws-ecr-scan-on-push", "Images not scanned on push", "security", "low", ("aws",),
         ("ecr:repository",), "ecr",
         "Known vulnerabilities in new images go unnoticed.",
         "Turn on scan on push for the repository.",
         lambda s: off(s.get("imageScanningConfiguration.scanOnPush"))),
    Rule("aws-ecr-mutable-tags", "Image tags can be overwritten", "security", "low", ("aws",),
         ("ecr:repository",), "ecr",
         "A pushed tag can be replaced, so the image a deploy pulls may not be the one that was tested.",
         "Set the repository's tags to immutable.",
         lambda s: None if s.get("imageTagMutability") is None
         else s.get("imageTagMutability") == "MUTABLE"),
    Rule("aws-elasticache-encryption", "Cache not encrypted", "security", "medium", ("aws",),
         ("elasticache:cluster",), "elasticache",
         "Cached data is stored or sent in the clear.",
         "Create an encrypted replacement (at rest and in transit) and move to it.",
         _cache_encryption),
    Rule("aws-secret-no-rotation", "Secret never rotates", "security", "medium", ("aws",),
         ("secretsmanager:secret",), "secretsmanager",
         "A leaked value stays valid until someone notices.",
         "Turn on automatic rotation.",
         lambda s: None if not s.read else s.get("RotationEnabled") is not True),
    Rule("aws-logs-no-retention", "Log group kept forever", "cost", "low", ("aws",),
         ("logs:log-group",), "logs",
         "Logs with no retention are billed for storage forever.",
         "Set a retention period that matches what you need.",
         lambda s: None if not s.read else s.get("retentionInDays") is None),
    Rule("aws-efs-unencrypted", "File system not encrypted", "security", "medium", ("aws",),
         ("elasticfilesystem:file-system",), "efs",
         "Files are stored in the clear.",
         "Create an encrypted file system and copy the data across.",
         lambda s: off(s.get("Encrypted"))),
    Rule("aws-cloudfront-http", "CDN serves plain HTTP", "security", "medium", ("aws",),
         ("cloudfront:distribution",), "cloudfront",
         "Viewers can reach it unencrypted.",
         "Set the viewer protocol policy to redirect HTTP to HTTPS.",
         lambda s: None if s.get("DefaultCacheBehavior.ViewerProtocolPolicy") is None
         else s.get("DefaultCacheBehavior.ViewerProtocolPolicy") == "allow-all"),
    Rule("aws-eks-logging", "Cluster control plane logs off", "security", "low", ("aws",),
         ("eks:cluster",), "eks",
         "Who did what on the cluster leaves no trace.",
         "Turn on at least the api and audit control plane logs.",
         _eks_logs),
    # Google Cloud
    Rule("gcp-sql-open", "Database open to the whole internet", "security", "high", ("gcp",),
         (gcp.SQL,), "",
         "The database has a public address that lets every address connect: only its password stands in the way.",
         "Remove 0.0.0.0/0 from its authorized networks and connect through the Cloud SQL Auth Proxy or a private IP.",
         _sql_open),
    Rule("gcp-sql-public-ip", "Database has a public address", "security", "medium", ("gcp",),
         (gcp.SQL,), "",
         "A public address puts the database one authorized network away from the internet.",
         "Give it a private IP and turn off the public one.",
         lambda s: on(s.get("settings.ipConfiguration.ipv4Enabled"))),
    Rule("gcp-sql-no-backups", "Database backups turned off", "reliability", "high", ("gcp",),
         (gcp.SQL,), "",
         "If the data is lost or damaged there is no copy to restore.",
         "Turn on automated backups and point-in-time recovery.",
         lambda s: off(s.get("settings.backupConfiguration.enabled"))),
    Rule("gcp-sql-plain", "Database accepts unencrypted connections", "security", "medium", ("gcp",),
         (gcp.SQL,), "",
         "Passwords and data can cross the network in plain text.",
         "Set the SSL mode to allow only encrypted connections.",
         _sql_plain),
    Rule("gcp-sql-zonal", "Production database in one zone", "reliability", "medium", ("gcp",),
         (gcp.SQL,), "",
         "When its zone fails, the database is down until the zone comes back.",
         "Set its availability to Regional (high availability).",
         lambda s: None if not s.get("settings.availabilityType")
         else s.get("settings.availabilityType") == "ZONAL",
         lambda s: s.prod),
    Rule("gcp-sql-deletion-protection", "Production database can be deleted in one step", "reliability",
         "medium", ("gcp",), (gcp.SQL,), "",
         "One wrong click or command deletes the instance and its automated backups.",
         "Turn on deletion protection.",
         _unset("settings.deletionProtectionEnabled"), lambda s: s.prod),
    Rule("gcp-bucket-object-acls", "Bucket access set object by object", "security", "low", ("gcp",),
         (GBUCKET,), "",
         "Object ACLs can make one file public without anything showing on the bucket.",
         "Turn on uniform bucket-level access, so only IAM decides who reads it.",
         lambda s: off(s.get("iamConfiguration.uniformBucketLevelAccess.enabled"))),
    Rule("gcp-vm-default-account", "VM runs as the default account with full access", "security", "high",
         ("gcp",), (gcp.VM,), "",
         "The Compute Engine default account usually holds Editor on the project, and the cloud-platform "
         "scope lets any process on the VM use all of it.",
         "Give the VM its own service account with only the roles it needs.",
         _default_account),
    Rule("gcp-vm-serial-port", "VM serial console reachable", "security", "medium", ("gcp",),
         (gcp.VM,), "",
         "Anyone with the right role can type into the VM's console, past its firewall and SSH keys.",
         "Remove the serial-port-enable metadata key or set it to false.",
         _serial_port),
    Rule("gcp-gke-legacy-abac", "Cluster uses legacy authorization", "security", "high", ("gcp",),
         (gcp.GKE,), "",
         "Legacy ABAC grants wide rights outside Kubernetes RBAC, so roles do not limit what workloads can do.",
         "Turn off legacy authorization and use RBAC.",
         lambda s: None if not s.read else s.get("legacyAbac.enabled") is True),
    Rule("gcp-gke-auto-upgrade", "Node pool skips automatic upgrades", "security", "low", ("gcp",),
         (gcp.GKE,), "",
         "Nodes stay on old versions with known flaws until someone upgrades them by hand.",
         "Turn on auto-upgrade for every node pool.",
         _auto_upgrade_off),
    # Oracle Cloud
    Rule("oci-adb-public", "Database open to the whole internet", "security", "high", ("oci",),
         ("AutonomousDatabase",), "",
         "The database has a public endpoint and no access list, so every address can try to sign in.",
         "Give it a private endpoint, or limit it to your own addresses with an access control list.",
         lambda s: None if not s.read else not s.get("privateEndpoint") and not s.get("subnetId")
         and not s.get("whitelistedIps")),
    Rule("oci-mysql-no-backups", "Database backups turned off", "reliability", "high", ("oci",),
         ("MysqlDbSystem",), "",
         "If the data is lost or damaged there is no copy to restore.",
         "Turn on automatic backups in the DB system's backup policy.",
         lambda s: off(s.get("backupPolicy.isEnabled"))),
    Rule("oci-db-no-ha", "Production database without high availability", "reliability", "medium",
         ("oci",), ("MysqlDbSystem", "DbSystem"), "",
         "When its host or fault domain fails, the database is down until it is rebuilt.",
         "Turn on high availability (MySQL HeatWave) or run two nodes (Base Database).",
         _oci_ha, lambda s: s.prod),
    Rule("oci-mysql-deletion-protection", "Production database can be deleted in one step", "reliability",
         "medium", ("oci",), ("MysqlDbSystem",), "",
         "One wrong click or command deletes the DB system.",
         "Turn on delete protection in its deletion policy.",
         lambda s: off(s.get("deletionPolicy.isDeleteProtected")), lambda s: s.prod),
    Rule("oci-vm-legacy-metadata", "VM answers the old metadata endpoint", "security", "medium", ("oci",),
         ("Instance",), "",
         "The legacy v1 metadata endpoint needs no header, so a forged request on the VM can read its credentials.",
         "Turn off the legacy metadata endpoints in the instance options.",
         lambda s: off(s.get("instanceOptions.areLegacyImdsEndpointsDisabled"))),
    Rule("oci-vm-transit-encryption", "VM volumes not encrypted in transit", "security", "low", ("oci",),
         ("Instance",), "",
         "Traffic between the VM and its block volumes crosses the network unencrypted.",
         "Turn on in-transit encryption for its paravirtualized volumes.",
         lambda s: off(s.get("launchOptions.isPvEncryptionInTransitEnabled"))),
    # Azure
    Rule("azure-storage-http", "Storage accepts plain HTTP", "security", "medium", ("azure",),
         (STORAGE,), "",
         "Data can travel to and from it unencrypted.",
         "Turn on Secure transfer required.",
         lambda s: off(s.get("supportsHttpsTrafficOnly"))),
    Rule("azure-storage-tls", "Storage accepts old TLS", "security", "medium", ("azure",),
         (STORAGE,), "",
         "TLS 1.0 and 1.1 have known weaknesses.",
         "Set the minimum TLS version to 1.2.",
         lambda s: None if s.get("minimumTlsVersion") is None
         else s.get("minimumTlsVersion") in ("TLS1_0", "TLS1_1")),
    Rule("azure-db-public-network", "Database open to public networks", "security", "medium", ("azure",),
         ("microsoft.sql/servers", *FLEX, "microsoft.documentdb/databaseaccounts"), "",
         "The server accepts connections from the internet, guarded only by its firewall rules.",
         "Turn off public network access and connect through a private endpoint.",
         _db_public),
    Rule("azure-db-no-ha", "Production database without high availability", "reliability", "medium",
         ("azure",), FLEX, "",
         "If the server fails, production waits for a restore.",
         "Turn on zone-redundant high availability.",
         _flex_ha, lambda s: s.prod),
    Rule("azure-db-short-backups", "Database backups kept less than 7 days", "reliability", "medium",
         ("azure",), FLEX, "",
         "A mistake noticed after a few days can no longer be undone.",
         "Keep backups for at least 7 days.",
         _short_backups),
    Rule("azure-vm-stopped-billed", "VM stopped but still billed", "cost", "medium", ("azure",),
         (VM,), "",
         "Stopped from inside the VM, Azure keeps the hardware and bills it by the hour.",
         "Stop it from Azure (deallocate) instead.",
         lambda s: None if s.r.state is None else s.r.state == "stopped"),
    Rule("azure-keyvault-purge", "Key vault can be purged", "reliability", "medium", ("azure",),
         ("microsoft.keyvault/vaults",), "",
         "A deleted vault or key can be purged at once, with no way back.",
         "Turn on purge protection.",
         lambda s: None if not s.read else s.get("enablePurgeProtection") is not True),
    Rule("azure-app-https", "Web app serves plain HTTP", "security", "medium", ("azure",),
         ("microsoft.web/sites",), "",
         "Visitors can reach it unencrypted.",
         "Turn on HTTPS only.",
         lambda s: off(s.get("httpsOnly"))),
    Rule("azure-aks-rbac", "Cluster without Kubernetes RBAC", "security", "high", ("azure",),
         ("microsoft.containerservice/managedclusters",), "",
         "Without RBAC every signed-in user can do everything on the cluster.",
         "Create the cluster again with RBAC on; it can't be turned on later.",
         lambda s: off(s.get("enableRBAC"))),
    Rule("azure-redis-non-ssl", "Cache accepts plain connections", "security", "medium", ("azure",),
         ("microsoft.cache/redis",), "",
         "Cache traffic can travel unencrypted.",
         "Turn off the non-SSL port.",
         lambda s: on(s.get("enableNonSslPort"))),
    Rule("azure-acr-admin", "Registry admin user on", "security", "medium", ("azure",),
         ("microsoft.containerregistry/registries",), "",
         "The admin user is one shared password with full push and pull rights.",
         "Turn off the admin user and use role assignments instead.",
         lambda s: on(s.get("adminUserEnabled"))),
    Rule("pve-firewall-off", "Firewall off on a public bridge", "security", "high", ("proxmox",),
         ("pve:vm", "pve:container"), "",
         "Anything on that bridge reaches every port of the guest.",
         "Turn on the firewall on the network device, add the rules it needs, then turn on the "
         "guest's firewall.",
         lambda s: None if s.r.facts.get("firewall_off") is None else bool(s.r.facts["firewall_off"]),
         unread="The token could not read the guest's configuration."),
    Rule("pve-no-backup", "No backup job", "reliability", "medium", ("proxmox",),
         ("pve:vm", "pve:container"), "",
         "A broken disk or a wrong command loses the guest for good.",
         "Add it to a backup job in Datacenter, Backup.",
         lambda s: off(s.r.facts.get("backed_up")),
         unread="The token could not read the backup jobs."),
    Rule("vsphere-old-snapshot", "Snapshot older than 7 days", "reliability", "medium",
         ("vsphere",), ("vsphere:vm",), "",
         "A snapshot grows with every write and can fill the datastore, which stops its VMs.",
         "Delete or consolidate the snapshot in vCenter, then keep copies in a backup instead.",
         lambda s: None if s.r.facts.get("snapshot_days") is None
         else s.r.facts["snapshot_days"] > 7),
    Rule("vsphere-long-off", "Powered off for more than 30 days", "cost", "low",
         ("vsphere",), ("vsphere:vm",), "",
         "Its disks still take datastore space.",
         "Delete the VM if nothing needs it, or export it and delete it from the datastore.",
         lambda s: None if s.r.facts.get("long_off") is None else s.r.facts["long_off"],
         unread="vCenter did not give what this rule needs."),
)}  # fmt: skip

_BY_TYPE: dict[tuple[str, str], list[Rule]] = defaultdict(list)
_ANY: dict[str, list[Rule]] = defaultdict(list)
for _rule in RULES.values():
    for _provider in _rule.providers:
        if _rule.types:
            for _type in _rule.types:
                _BY_TYPE[_provider, _type].append(_rule)
        else:
            _ANY[_provider].append(_rule)


def rules_for(r: Resource) -> list[Rule]:
    return _BY_TYPE.get((r.provider, r.type), []) + (_ANY.get(r.provider, []) if r.kind else [])


# the on-premises reads each rule stands on
_PVE_READS = {
    "vsphere-old-snapshot": ("vsphere:vm",),
    "vsphere-long-off": ("vsphere:vm", "vsphere:event"),
    "pve-firewall-off": ("pve:vm", "pve:container", "pve:vm_firewall", "pve:cluster_firewall",
                         "pve:bridge"),
    "pve-no-backup": ("pve:vm", "pve:container", "pve:backup_job"),
}  # fmt: skip


def _gaps(provider: str, rows: list[Coverage]) -> list[dict]:
    """The reads this scan missed, each with the rules that needed it. A region AWS has not
    turned on for the account holds nothing to check, so it is no gap."""
    out: dict[tuple[str, str], dict] = {}
    for c in rows:
        if c.status not in ("denied", "failed"):
            continue
        if provider == "azure":
            if c.service != "resource-graph":
                continue
            needs = [r.id for r in RULES.values() if "azure" in r.providers]
        elif provider in ("gcp", "oci"):  # one search lists every type; a type's own read its rules
            needs = [r.id for r in RULES.values() if provider in r.providers
                     and (c.service in ("cloud-asset", "resource-search") or c.service in r.types)]  # fmt: skip
        elif provider in ("proxmox", "vsphere"):
            needs = [rid for rid, reads in _PVE_READS.items() if c.service in reads]
        elif provider in ("digitalocean", "cloudflare"):
            needs = [r.id for r in RULES.values() if c.service in r.types]
        elif provider != "aws":
            continue
        else:
            needs = [r.id for r in RULES.values()
                     if "aws" in r.providers and r.service in (c.service, "")]  # fmt: skip
        if not needs:
            continue
        if c.status == "denied":
            reason = c.message or f"The cloud refused {c.action or 'the read'}."
        else:
            reason = c.message or "The read failed."
        line = out.setdefault((c.service, reason), {"regions": [], "rules": needs})
        line["regions"].append(c.region)
    return [{"service": service, "reason": f"{', '.join(sorted(line['regions']))}: {reason}",
             "rules": line["rules"]} for (service, reason), line in out.items()]  # fmt: skip


async def run(state, account_id: str, now: datetime) -> None:
    """Grades one account from what its scan just stored, in one transaction."""
    async with state.sessionmaker() as session:
        account = await session.get(Account, account_id)
        if account is None:
            return
        resources = list(
            await session.scalars(select(Resource).where(Resource.account_id == account_id))
        )
        docs = dict(
            (await session.execute(
                select(Properties.resource_id, Properties.doc)
                .where(Properties.account_id == account_id)
            )).all()
        )  # fmt: skip
        coverage = list(
            await session.scalars(select(Coverage).where(Coverage.account_id == account_id))
        )
        checks: dict[str, str] = {}
        skipped: dict[str, dict[str, str]] = {}
        fired: set[tuple[str, str]] = set()
        passed: set[tuple[str, str]] = set()
        for r in resources:
            seen = Seen(r, docs.get(r.id), now)
            fresh = utc(r.last_seen) == utc(now)  # a kept row from a failed read is older
            done = []
            for rule in rules_for(r):
                # what the cloud made itself is not the person's to fix: its findings resolve
                if r.ownership == "cloud_made" or not rule.when(seen):
                    if fresh:  # no longer applies (retagged off prod, say): its finding resolves
                        passed.add((r.id, rule.id))
                    continue
                result = rule.fires(seen) if fresh else None
                if result is None:
                    skipped.setdefault(r.id, {})[rule.id] = rule.unread if fresh else NOT_READ
                    continue
                done.append(rule.id)
                (fired if result else passed).add((r.id, rule.id))
            if done:
                checks[r.id] = " ".join(done)
        # a finding put aside is opened again once its last day has passed; one whose problem is
        # gone (it passed in this scan) stays put and resolves below
        reopened = await reopen_due(state, session, {account_id}, now, passed)
        existing = {
            (f.resource_id, f.rule): (f.id, f.status)
            for f in await session.scalars(select(Finding).where(Finding.account_id == account_id))
        }
        first = await session.get(Grade, account_id) is None  # the first scan tells only the page
        arrived = [RULES[k[1]].severity for k in fired if k not in existing or existing[k][1] == "resolved" or k in reopened]  # fmt: skip
        new, seen_again, back, resolved = [], [], [], []
        for key in fired:
            if key not in existing:
                rule = RULES[key[1]]
                new.append({"id": uuid.uuid4().hex, "account_id": account_id,
                            "resource_id": key[0], "rule": rule.id, "category": rule.category,
                            "severity": rule.severity, "status": "open", "found_at": now,
                            "seen_at": now})  # fmt: skip
                continue
            fid, status = existing[key]
            (back if status == "resolved" else seen_again).append({"fid": fid, "old": status})
        for key in passed:
            if key in existing and existing[key][1] in ("open", "dismissed"):
                resolved.append({"fid": existing[key][0], "old": existing[key][1]})
        table = Finding.__table__
        # each update names the status it read: a dismiss or reopen made meanwhile is kept
        guarded = table.update().where(
            table.c.id == bindparam("fid"), table.c.status == bindparam("old")
        )
        conn = await session.connection()
        if new:
            await conn.execute(table.insert(), new)
        if seen_again:
            await conn.execute(guarded.values(seen_at=now), seen_again)
        if back:
            await conn.execute(
                guarded.values(status="open", found_at=now, seen_at=now, resolved_at=None,
                               dismissed_by=None, dismissed_at=None, dismissed_until=None,
                               reason=None), back)  # fmt: skip
        if resolved:
            await conn.execute(guarded.values(status="resolved", resolved_at=now), resolved)
        await session.execute(
            delete(Finding).where(
                Finding.account_id == account_id,
                Finding.resource_id.notin_(select(Resource.id).where(Resource.account_id == account_id))
                | Finding.rule.notin_(list(RULES)),
            )
        )  # fmt: skip
        await session.merge(Grade(account_id=account_id, graded_at=now, checks=checks,
                                  skipped=skipped, gaps=_gaps(account.provider, coverage)))  # fmt: skip
        await session.commit()
    if arrived and not first:
        await _tell_new(state, arrived)
    await _price(state, account_id)


_reopening = asyncio.Lock()


async def reopen_due(
    state, session, account_ids: set[str], now: datetime, gone: set | frozenset = frozenset()
) -> set[tuple[str, str]]:
    """Opens again the dismissed findings whose last day has passed, each with an audit row ("no
    audit, no change": one the hub can't record stays dismissed until the next read). `gone`:
    findings whose problem is no longer there; they are left for the scan to resolve. One lock, so
    two readers at once reopen a finding once. shortcut: one process, as `environments.saving`."""
    async with _reopening:
        due = (await session.execute(
            select(Finding, Resource.name, Resource.type, Resource.provider)
            .join(Resource, Resource.id == Finding.resource_id)
            .where(Finding.account_id.in_(account_ids), Finding.status == "dismissed",
                   Finding.dismissed_until < now.date())
        )).all()  # fmt: skip
        done: set[tuple[str, str]] = set()
        for f, name, kind, cloud in due:
            if (f.resource_id, f.rule) in gone:
                continue
            try:
                record = await state.audit.begin_app(AppAuditEntry(
                    SYSTEM_ACTOR, "infra", "infra_finding_expire", "finding", name,
                    {"rule": f.rule, "type": kind, "cloud": cloud}))  # fmt: skip
            except AuditUnavailable:
                continue
            moved = await session.execute(
                update(Finding).where(Finding.id == f.id, Finding.status == "dismissed")
                .values(status="open", found_at=now, dismissed_by=None, dismissed_at=None,
                        dismissed_until=None, reason=None)
            )  # fmt: skip
            await session.commit()
            if moved.rowcount == 0:  # someone else moved it while the audit waited
                await state.audit.finish(record, "failed", "The finding had already changed.")
                continue
            await state.audit.finish(record, "succeeded", None)
            done.add((f.resource_id, f.rule))
        return done


def is_open(today: date | None = None):
    """Open as the pages show it: open, or put aside until a day that has passed (only a scan
    writes that change). shortcut: readers without the app's clock use the real UTC day."""
    today = today or datetime.now(UTC).date()
    return or_(
        Finding.status == "open",
        and_(Finding.status == "dismissed", Finding.dismissed_until < today),
    )


def _status_is(status: str, today: date):
    if status == "open":
        return is_open(today)
    if status == "dismissed":
        return and_(
            Finding.status == "dismissed",
            or_(Finding.dismissed_until.is_(None), Finding.dismissed_until >= today),
        )
    return Finding.status == status


def shown_status(f: Finding, today: date) -> str:
    due = f.status == "dismissed" and f.dismissed_until is not None and f.dismissed_until < today
    return "open" if due else f.status


async def _tell_new(state, severities: list[str]) -> None:
    """One notice for the problems this scan found or found again. It holds no names: it goes to
    everybody with a role in Cloud. shortcut: a notice the hub did not take is not sent again (the
    Grade page lists the findings), upgrade if people ask to be sure they were told."""
    n = len(severities)
    try:
        await state.hub_cloud.notify(
            f"Cloud found {n} new problem{'s' if n > 1 else ''}",
            "/#/infra/grade",
            level="warning" if "high" in severities else "info",
        )
    except Exception:
        log.exception("Telling about new findings failed; the scan is kept")


# The findings that get an amount: what each would save a month, from the public list prices.
PRICED = ("unattached-disk", "stopped-vm-disks", "aws-ebs-gp2")


def _disk(r: Resource) -> tuple[float, str | None] | None:
    size = (r.cells or {}).get("size")
    return (
        (float(size), (r.cells or {}).get("volume_type")) if isinstance(size, int | float) else None
    )


async def _price(state, account_id: str) -> None:
    """Writes `saves_usd` on the account's open cost findings after a scan; a price that cannot be
    had leaves it empty ("Price not known"), and nothing here fails the scan."""
    from omnikrux.cloud.http import CloudError
    from omnikrux.infra.cost import estimate

    try:
        async with state.sessionmaker() as session:
            rows = (await session.execute(
                select(Finding, Resource).join(Resource, Resource.id == Finding.resource_id)
                .where(Finding.account_id == account_id, Finding.status == "open",
                       Finding.rule.in_(PRICED))
            )).all()  # fmt: skip
            vms = [r.id for f, r in rows if f.rule == "stopped-vm-disks"]
            held: dict[str, list[Resource]] = defaultdict(list)
            if vms:
                for c in await session.scalars(
                    select(Resource).where(Resource.parent_id.in_(vms), Resource.kind == "disk")
                ):
                    held[c.parent_id].append(c)
        wanted: dict[str, list[str]] = {}  # finding id -> the keys of its definitions
        defs = []

        def add(f: Finding, r: Resource, disk, kind, tag) -> str:
            key = f"{f.id}:{len(defs)}:{tag}"
            defs.append({"key": key, "provider": r.provider, "account_id": account_id,
                         "region": r.region, "type": "disk",
                         "core": {"disk_type": kind, "size_gb": disk[0]}})  # fmt: skip
            return key

        for f, r in rows:
            if f.rule == "stopped-vm-disks":  # only when every disk of the VM is known
                disks = [_disk(c) for c in held[r.id]]
                if not disks or len(disks) != r.facts.get("disks") or None in disks:
                    wanted[f.id] = []
                    continue
                wanted[f.id] = [add(f, r, d, d[1], "+") for d in disks]
            elif (disk := _disk(r)) is None:
                wanted[f.id] = []
            elif f.rule == "aws-ebs-gp2":
                wanted[f.id] = [add(f, r, disk, "gp2", "+"), add(f, r, disk, "gp3", "-")]
            else:
                wanted[f.id] = [add(f, r, disk, disk[1], "+")]
        lines = {}
        if defs:
            try:
                accounts = {a["id"]: a for a in await state.hub_cloud.accounts()}
            except CloudError:
                accounts = {}
            lines = {
                x["address"]: x["monthly_usd"] for x in (await estimate(state, accounts, defs))[0]
            }
        saves: dict[str, float | None] = {}
        for fid, keys in wanted.items():
            got = [lines.get(k) for k in keys]
            saves[fid] = (
                None
                if not keys or None in got
                else round(
                    sum(v if k.endswith("+") else -v for k, v in zip(keys, got, strict=True)), 2
                )
            )
        async with state.sessionmaker() as session:  # a second, short transaction
            for fid, amount in saves.items():
                await session.execute(
                    update(Finding).where(Finding.id == fid).values(saves_usd=amount)
                )
            await session.commit()
    except Exception:
        log.exception("Pricing the findings of %s failed; they show no amount", account_id)
        async with state.sessionmaker() as session:
            await session.execute(
                update(Finding).where(Finding.account_id == account_id).values(saves_usd=None)
            )
            await session.commit()


# The API.

router = APIRouter()

Status = Literal["open", "dismissed", "resolved"]


def _set(**values) -> Callable:
    return lambda code, address, state: code_edit.with_fields(code, address, values)


def _tag(name: str, column: str) -> Callable:
    """The state's service or environment name added to the block's `tags` (Google, Hetzner: `labels`,
    GKE: `resource_labels`, Cloud SQL: `settings.user_labels`, OCI: `freeform_tags`), when it holds
    them as a literal map."""

    def fix(code, address, state):
        value = getattr(state, column)
        if not value:
            raise ValueError("no value to tag with")
        if address.startswith("digitalocean_"):
            return _do_tag(code, address, f"{name}:{value}")
        field = {"google": "labels", "hcloud": "labels", "oci": "freeform_tags"}.get(
            address.split("_")[0], "tags"
        )
        if address.startswith("google_") and not re.fullmatch(r"[a-z0-9_-]{1,63}", value):
            raise ValueError("Google labels take lower-case letters, digits, _ and - only")
        if address.startswith("google_sql_database_instance."):
            return code_edit.with_nested_map(
                code, address, "settings", {"user_labels": {name: value}}
            )
        if address.startswith("google_container_cluster."):
            field = "resource_labels"
        return code_edit.with_fields(code, address, {field: {name: value}}, merge=True)

    return fix


def _do_tag(code, address, tag: str) -> dict[str, str]:
    """DigitalOcean tags are a list of words, so a pair is one word: `service:shop`."""
    if not re.fullmatch(r"[A-Za-z0-9_:-]{1,255}", tag):
        raise ValueError("DigitalOcean tags take letters, digits, _, - and : only")
    items = code_edit.find(code, address).items or []
    held = next((i.value for i in items if i.name == "tags"), None)
    current = code_edit.literal(held) if held is not None else None
    if not isinstance(current, list):
        raise ValueError("tags is not written as a list.")  # noqa: TRY004
    return code_edit.with_fields(code, address, {"tags": [*current, tag]})


def _s3_public_access(code, address, state):
    blocked = {"block_public_acls": True, "block_public_policy": True,
               "ignore_public_acls": True, "restrict_public_buckets": True}  # fmt: skip
    return code_edit.with_beside(code, address, "aws_s3_bucket_public_access_block", "bucket",
                                 blocked)  # fmt: skip


# Rules with a safe automatic fix, per OpenTofu type ("*" any): a function of (code, address,
# state) to the fixed code, ValueError when this code can't take it. Safe means in place, no cost
# and no data at risk, so encryption (replaces), backups (cost) and purge protection (can't be
# undone) keep their fix text only, and so does the owner tag (OmniKrux can't know the owner).
FIXES: dict[str, dict[str, Callable]] = {
    "public-storage": {
        "aws_s3_bucket": _s3_public_access,
        "azurerm_storage_account": _set(allow_nested_items_to_be_public=False),
        "google_storage_bucket": _set(public_access_prevention="enforced"),
        "oci_objectstorage_bucket": _set(access_type="NoPublicAccess"),
        "digitalocean_spaces_bucket": _set(acl="private"),
    },
    "dnssec-off": {
        "cloudflare_zone": lambda code, address, state: code_edit.with_beside(
            code, address, "cloudflare_zone_dnssec", "zone_id", {"status": "active"}
        )
    },
    "aws-rds-deletion-protection": {"aws_db_instance": _set(deletion_protection=True)},
    "aws-rds-minor-upgrade": {"aws_db_instance": _set(auto_minor_version_upgrade=True)},
    "aws-ebs-gp2": {"aws_ebs_volume": _set(type="gp3")},
    "azure-storage-http": {"azurerm_storage_account": _set(https_traffic_only_enabled=True)},
    "azure-storage-tls": {"azurerm_storage_account": _set(min_tls_version="TLS1_2")},
    "no-service-tag": {"*": _tag("service", "service")},
    "no-env-tag": {"*": _tag("environment", "environment")},
}


def _fixer(rule: str, address: str | None) -> Callable | None:
    fixes = FIXES.get(rule, {})
    if not address or "[" in address:  # one of count or for_each: the block writes them all
        return None
    return fixes.get(address.split(".")[0], fixes.get("*"))


async def _written(session, rids) -> dict[str, tuple[str, SplitState, Environment]]:
    """Each resource that has a block in its environment's written code: its address, state and
    environment."""
    members = list(await session.execute(
        select(SplitMember.resource_id, SplitMember.address, SplitState)
        .join(SplitState, SplitState.id == SplitMember.state_id)
        .where(SplitMember.resource_id.in_(rids), SplitMember.address.is_not(None),
               SplitState.environment_id.is_not(None))
    ))  # fmt: skip
    envs = {e.id: e for e in await session.scalars(
        select(Environment).where(Environment.id.in_({s.environment_id for _, _, s in members})))}  # fmt: skip
    return {rid: (address, state, envs[state.environment_id]) for rid, address, state in members
            if state.environment_id in envs and envs[state.environment_id].code}  # fmt: skip


FINDINGS_CAP = 1000  # shortcut: no paging, the list stops at 1000; page when an estate needs more


class Dismiss(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    until: date | None = None  # the last day it stays aside; none: until someone opens it again


def letter(score: int | None) -> str | None:
    if score is None:
        return None
    return next((x for x, low in (("A", 90), ("B", 80), ("C", 70), ("D", 60)) if score >= low), "F")


TAG_RULES = frozenset({"no-owner-tag", "no-service-tag", "no-env-tag"})


def tally() -> list:
    """[checked weight, passed weight, a high or medium rule failed, a rule beyond tags ran]."""
    return [0, 0, False, False]


def _count(points: list, rule: Rule, failed: bool) -> None:
    weight = WEIGHT[rule.severity]
    points[0] += weight
    points[1] += 0 if failed else weight
    points[2] |= failed and rule.severity != "low"
    points[3] |= rule.id not in TAG_RULES


def merged(found) -> list:
    out = tally()
    for p in found:
        out = [out[0] + p[0], out[1] + p[1], out[2] or p[2], out[3] or p[3]]
    return out


def _score(points: list, tags_count: bool = False) -> int | None:
    """Nothing but tag rules says nothing about the resource, so it has no score (`tags_count`
    keeps one: the tidiness category is made of tags). Low findings alone never give an F."""
    checked, passed, serious, real = points
    if not checked or not (real or tags_count):
        return None
    score = round(100 * passed / checked)
    return score if serious else max(score, 60)


async def resource_weights(session, ids) -> dict[str, list]:
    """Each graded resource's tally, the grade's sums one resource at a time."""
    failing = set(
        (await session.execute(
            select(Finding.resource_id, Finding.rule)
            .where(Finding.account_id.in_(ids), is_open())
        )).all()
    )  # fmt: skip
    weights: dict[str, list] = defaultdict(tally)
    for g in await session.scalars(select(Grade).where(Grade.account_id.in_(ids))):
        for rid, line in g.checks.items():
            for rule_id in line.split():
                if rule_id in RULES:
                    _count(weights[rid], RULES[rule_id], (rid, rule_id) in failing)
    return weights


async def _environments(session, ids: set[str]) -> tuple[dict[str, str], dict[str, Environment]]:
    """Each resource's environment: its accepted state's, else the one that made it."""
    found = dict(
        (await session.execute(
            select(SplitMember.resource_id, SplitState.environment_id)
            .join(SplitState, SplitState.id == SplitMember.state_id)
            .where(SplitMember.account_id.in_(ids), SplitState.environment_id.is_not(None))
        )).all()
    )  # fmt: skip
    for rid, env in await session.execute(
        select(Resource.id, Resource.environment_id).where(
            Resource.account_id.in_(ids), Resource.environment_id.is_not(None)
        )
    ):
        found.setdefault(rid, env)
    envs = {e.id: e for e in await session.scalars(select(Environment))}
    return found, envs


async def _scope(request: Request, session, environment: str | None):
    v = await view(request, session)
    env_of, envs = await _environments(session, v.ids)
    if environment is not None and environment not in envs:
        raise fail(404, "not_found", "This environment no longer exists.")
    return v, env_of, envs


def _named(why, ids: set[str]) -> list[dict]:
    return [{"rule": x, "title": RULES[x].title, "service": s, "reason": r}
            for x, s, r in why if x in ids]  # fmt: skip


@router.get("/grade")
async def grade(
    request: Request, session: Session, environment: str | None = None, resource: str | None = None
) -> dict:
    v, env_of, envs = await _scope(request, session, environment)
    if resource is not None and not await session.scalar(
        select(Resource.id).where(Resource.id == resource, Resource.account_id.in_(v.ids))
    ):
        raise fail(404, "not_found", "This resource is no longer in the inventory.")

    everything = scopes(identity_of(request), "infra").all

    def keep(rid: str) -> bool:
        if not everything and rid not in env_of:  # outside the caller's environments
            return False
        return (environment is None or env_of.get(rid) == environment) and resource in (None, rid)

    grades = list(await session.scalars(select(Grade).where(Grade.account_id.in_(v.ids))))
    open_ = list(
        await session.scalars(
            select(Finding).where(
                Finding.account_id.in_(v.ids), is_open(request.app.state.clock().date())
            )
        )
    )
    failing = {(f.resource_id, f.rule) for f in open_}
    totals: dict[str, list] = defaultdict(tally)  # by scope key
    ran: set[str] = set()
    checked_resources: set[str] = set()
    not_run: set[str] = set()
    why: dict[tuple[str, str, str], None] = {}  # (rule, service, reason)
    for g in grades:
        in_scope = False
        for rid, line in g.checks.items():
            if not keep(rid):
                continue
            in_scope = True
            env = env_of.get(rid)
            for rule_id in line.split():
                rule = RULES.get(rule_id)
                if rule is None:
                    continue
                ran.add(rule_id)
                checked_resources.add(rid)
                for key in ("all", rule.category, f"env:{env}" if env else None):
                    if key:
                        _count(totals[key], rule, (rid, rule_id) in failing)
        for rid, missed in g.skipped.items():
            if not keep(rid):
                continue
            in_scope = True
            for rule_id, reason in missed.items():
                not_run.add(rule_id)
                service = RULES[rule_id].service if rule_id in RULES else ""
                why[(rule_id, service or "scan", reason)] = None
        # An unread service may hold this state's resources too, so a state shows its account's gaps.
        if resource is None and (in_scope or (environment is None and everything)):
            for gap in g.gaps:
                not_run.update(gap["rules"])
                for rule_id in gap["rules"]:
                    why[(rule_id, gap["service"], gap["reason"])] = None
    shown = [f for f in open_ if keep(f.resource_id)]
    counts = Counter(f.severity for f in shown)
    by_category = Counter(f.category for f in shown)
    by_env = Counter(env_of.get(f.resource_id) for f in shown)
    score = _score(totals["all"])
    not_run = {x for x in not_run - ran if x in RULES}
    of_category = {c: _score(totals[c], tags_count=True) for c in CATEGORIES}
    of_state = {k[4:]: _score(totals[k]) for k in totals if k.startswith("env:")}
    states = sorted(
        {k[4:] for k in totals if k.startswith("env:")} | {e for e in by_env if e},
        key=lambda e: label(envs[e]) if e in envs else e,
    )
    return {
        "score": score, "letter": letter(score),
        "tags_only": score is None and bool(totals["all"][0]),
        "checked": len(ran), "not_checked": len(not_run), "resources": len(checked_resources),
        "not_checked_why": _named(why, not_run),
        "partly_why": _named(why, ran),  # ran, but missed some resources or regions
        "counts": {s: counts.get(s, 0) for s in SEVERITIES},
        "categories": [
            {"category": c, "score": of_category[c], "letter": letter(of_category[c]),
             "open": by_category.get(c, 0)} for c in CATEGORIES
        ],
        "states": [
            {"environment_id": e, "name": label(envs[e]) if e in envs else e,
             "score": of_state.get(e), "letter": letter(of_state.get(e)),
             "tags_only": e in of_state and of_state[e] is None, "open": by_env.get(e, 0)} for e in states if environment in (None, e) and resource is None
        ],
        "graded_at": iso(min((g.graded_at for g in grades), default=None)),
    }  # fmt: skip


def finding_out(
    f: Finding,
    r: Resource,
    env_id: str | None,
    envs: dict,
    address: str | None = None,
    today: date | None = None,
) -> dict:
    """`address`: the resource's block in written code, when it has one."""
    rule = RULES.get(f.rule)
    return {
        "id": f.id, "rule": f.rule,
        "title": rule.title if rule else f.rule, "why": rule.why if rule else "",
        "expires": r.facts.get("expires") if f.rule == "cert-expiring" else None,
        "fix": rule.fix if rule else "",
        "category": f.category, "severity": f.severity,
        "status": shown_status(f, today) if today else f.status,
        "resource_id": f.resource_id, "resource_name": r.name, "resource_type": r.type,
        "provider": r.provider, "region": r.region,
        "environment_id": env_id,
        "environment_name": label(envs[env_id]) if env_id in envs else None,
        "environment_service": envs[env_id].service if env_id in envs else None,
        "found_at": iso(f.found_at), "dismissed_by": f.dismissed_by,
        "dismissed_at": iso(f.dismissed_at), "reason": f.reason,
        "dismissed_until": f.dismissed_until.isoformat() if f.dismissed_until else None,
        "fixable": _fixer(f.rule, address) is not None,
        "saves_usd": f.saves_usd if f.rule in PRICED else None,
    }  # fmt: skip


# The rules whose finding is an entry point from the internet; Security lists them as such.
EXPOSURE = {"open-admin-ports", "all-ports-open", "kubernetes-api-open", "aws-rds-public",
            "gcp-sql-open", "gcp-sql-public-ip", "oci-adb-public", "azure-db-public-network",
            "public-storage", "aws-lb-http", "pve-firewall-off"}  # fmt: skip


def _exposure(r: Resource) -> dict:
    """Where the entry point is, where known: its public address (else the first one), the open
    ports a firewall rule read, and what kind of thing it is. Never a secret."""

    def public(ip: str) -> bool:
        try:
            return ipaddress.ip_address(ip).is_global
        except ValueError:
            return False

    ips = [ip for ip in r.ips or [] if isinstance(ip, str)]
    ports = r.facts.get("open_ports")
    return {"address": next((ip for ip in ips if public(ip)), ips[0] if ips else None),
            "ports": ports if isinstance(ports, list) else None,
            "resource_kind": r.kind or r.type}  # fmt: skip


internal = APIRouter(prefix="/internal")


@internal.get("/security")
async def security(session: Session) -> dict:
    """Each account's security score and open security findings, read only, for the Compliance
    app through the hub relay (only Compliance may ask). The whole install, as the grade has it:
    nothing is graded again here."""
    # shortcut: every Viewer on Compliance sees all accounts, not only their Cloud scopes; pass the
    # person's scopes through the relay once Compliance shows findings per person.
    accounts = list(await session.scalars(select(Account).order_by(Account.name, Account.id)))
    grades = {g.account_id: g for g in await session.scalars(select(Grade))}
    rows = (await session.execute(
        select(Finding, Resource)
        .join(Resource, Resource.id == Finding.resource_id)
        .where(is_open(), Finding.category == "security")
        .order_by(Finding.found_at, Finding.id)
        .limit(FINDINGS_CAP + 1)
    )).all()  # fmt: skip
    failing = set((await session.execute(  # every one, past the cap too: the score needs them
        select(Finding.resource_id, Finding.rule)
        .where(is_open(), Finding.category == "security")
    )).all())  # fmt: skip
    found: dict[str, list[dict]] = defaultdict(list)
    for f, r in rows[:FINDINGS_CAP]:
        rule = RULES.get(f.rule)
        item = {
            "rule": f.rule, "title": rule.title if rule else f.rule, "severity": f.severity,
            "resource": r.name, "type": r.type, "region": r.region, "found_at": iso(f.found_at),
        }  # fmt: skip
        if f.rule in EXPOSURE:
            item["exposure"] = _exposure(r)
        found[f.account_id].append(item)

    def score(g: Grade | None) -> int | None:
        points = tally()
        for rid, line in (g.checks if g else {}).items():
            for rule_id in line.split():
                rule = RULES.get(rule_id)
                if rule is not None and rule.category == "security":
                    _count(points, rule, (rid, rule_id) in failing)
        return _score(points)

    out = []
    for a in accounts:
        g, points = grades.get(a.id), score(grades.get(a.id))
        out.append({
            "id": a.id, "name": a.name, "provider": a.provider,
            "graded_at": iso(g.graded_at) if g else None, "updated_at": iso(a.updated_at),
            "error": (a.error or {}).get("message"), "score": points, "letter": letter(points),
            "findings": found[a.id],
        })  # fmt: skip
    return {"accounts": out, "truncated": len(rows) > FINDINGS_CAP}


@router.get("/grade/findings")
async def findings(
    request: Request,
    session: Session,
    environment: str | None = None,
    resource: str | None = None,
    category: Literal["security", "reliability", "cost", "tidiness"] | None = None,
    severity: Literal["high", "medium", "low"] | None = None,
    status: Annotated[Status, Query()] = "open",
) -> dict:
    v, env_of, envs = await _scope(request, session, environment)
    today = request.app.state.clock().date()
    query = (
        select(Finding, Resource)
        .join(Resource, Resource.id == Finding.resource_id)
        .where(Finding.account_id.in_(v.ids), _status_is(status, today))
    )
    if resource is not None:
        query = query.where(Finding.resource_id == resource)
    if category is not None:
        query = query.where(Finding.category == category)
    if severity is not None:
        query = query.where(Finding.severity == severity)
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    rows = [
        (f, r) for f, r in (await session.execute(query)).all()
        if environment is None or env_of.get(f.resource_id) == environment
    ]  # fmt: skip
    rows.sort(
        key=lambda x: (rank.get(x[0].severity, 9), -utc(x[0].found_at).timestamp(), x[1].name)
    )
    shown = rows[:FINDINGS_CAP]
    written = await _written(session, {f.resource_id for f, _ in shown if f.rule in FIXES})
    cost = [f for f, _ in rows if f.category == "cost"]
    return {
        "saving": {
            "usd": round(sum(f.saves_usd or 0 for f in cost), 2),
            "unknown": sum(f.saves_usd is None for f in cost),
        },
        "items": [
            finding_out(
                f, r, env_of.get(f.resource_id), envs, written.get(f.resource_id, (None,))[0], today
            )
            for f, r in shown
        ],
        "total": len(rows),
    }


@router.get("/grade/rules")
async def rule_list() -> dict:
    return {"items": [{"id": r.id, "title": r.title, "category": r.category,
                       "severity": r.severity, "providers": list(r.providers),
                       "fixable": r.id in FIXES} for r in RULES.values()]}  # fmt: skip


async def _finding(request: Request, session, finding_id: str) -> tuple[Finding, Resource]:
    v = await view(request, session)
    f = await session.get(Finding, finding_id)
    r = await session.get(Resource, f.resource_id) if f is not None else None
    if f is None or r is None or f.account_id not in v.ids:
        raise fail(404, "not_found", "This finding is no longer in the grade.")
    return f, r


async def _answer(session, f: Finding, r: Resource) -> dict:
    env_of, envs = await _environments(session, {f.account_id})
    written = await _written(session, {r.id})
    return finding_out(f, r, env_of.get(r.id), envs, written.get(r.id, (None,))[0])


async def _move(request, session, f: Finding, r: Resource, action, details: dict, values: dict):
    """Audited status change, written only if no scan moved the finding while the audit waited."""
    record = await begin(request, action, "finding", r.name,
                         {"rule": f.rule, "type": r.type, "cloud": r.provider, **details})  # fmt: skip
    moved = await session.execute(
        update(Finding).where(Finding.id == f.id, Finding.status == f.status).values(**values)
    )
    await session.commit()
    if not moved.rowcount:
        now = await session.scalar(select(Finding.status).where(Finding.id == f.id))
        await finish(
            request, record, False, f"A scan changed this finding first ({now or 'gone'})."
        )
        if now is None:
            raise fail(404, "not_found", "This finding is no longer in the grade.")
        raise fail(409, now, f"A scan marked this finding {now} meanwhile.")
    await finish(request, record, True)
    await session.refresh(f)
    return await _answer(session, f, r)


@router.post("/grade/findings/{finding_id}/dismiss")
async def dismiss(finding_id: str, body: Dismiss, request: Request, session: Session) -> dict:
    f, r = await _finding(request, session, finding_id)
    now = request.app.state.clock()
    if (shown := shown_status(f, now.date())) != "open":
        raise fail(409, shown, f"This finding is {shown}; only an open one can be dismissed.")
    # a day of slack each way: the browser counts its own local days, the server counts UTC
    today = now.date()
    if body.until is not None and not today - timedelta(days=1) < body.until <= today + timedelta(
        days=366
    ):
        raise fail(422, "bad_date", "Pick a day from tomorrow to a year ahead.")
    return await _move(request, session, f, r, "infra_finding_dismiss",
                       {"reason": body.reason, "until": body.until and body.until.isoformat()},
                       {"status": "dismissed", "reason": body.reason, "dismissed_by": actor_of(request),
                        "dismissed_at": now, "dismissed_until": body.until})  # fmt: skip


@router.post("/grade/findings/{finding_id}/reopen")
async def reopen(finding_id: str, request: Request, session: Session) -> dict:
    f, r = await _finding(request, session, finding_id)
    if f.status != "dismissed":
        raise fail(
            409, f.status, f"This finding is {f.status}; only a dismissed one can be reopened."
        )
    return await _move(
        request,
        session,
        f,
        r,
        "infra_finding_reopen",
        {},
        {
            "status": "open",
            "dismissed_by": None,
            "dismissed_at": None,
            "reason": None,
            "dismissed_until": None,
        },
    )


@router.post("/grade/findings/{finding_id}/fix", status_code=201)
async def fix(finding_id: str, request: Request, session: Session) -> dict:
    """The rule's safe fix written into the resource's block, as a plan in its state. The finding
    closes when the next scan finds the resource fixed."""
    f, r = await _finding(request, session, finding_id)
    if (shown := shown_status(f, request.app.state.clock().date())) != "open":
        raise fail(409, shown, f"This finding is {shown}; only an open one can be fixed.")
    address, state, environment = (await _written(session, {r.id})).get(r.id, (None, None, None))
    fixer = _fixer(f.rule, address)
    try:
        if fixer is None:
            raise ValueError("no fix")
        files = fixer(environment.code, address, state)
    except (ValueError, LookupError):
        raise fail(409, "no_code_fix", "OmniKrux can't write this fix into the code. Follow the "
                   "fix text instead.") from None  # fmt: skip
    title = RULES[f.rule].title if f.rule in RULES else f.rule
    plan = await code_edit.plan_edit(request, session, environment, files, "grade_fix",
                                     f"Grade fix: {title} on {address}")  # fmt: skip
    return {"plan": plan_out(plan, environment), "environment_id": environment.id}
