"""A fake AWS account, Azure subscription, Google Cloud project and OCI tenancy for the grade: for every rule one resource it fires on
and one it passes, shaped as the readers store them. No cloud is reached."""

from datetime import timedelta

from omnikrux.infra import rules
from omnikrux.infra.models import Resource
from omnikrux.infra.providers.aws import KIND as AWS_KIND
from omnikrux.infra.providers.azure import KIND as AZURE_KIND
from omnikrux.infra.providers.base import Found, redact
from omnikrux.infra.providers.digitalocean import LISTS as DO_LISTS
from omnikrux.infra.providers.gcp import KIND as GCP_KIND
from omnikrux.infra.providers.hetzner import _LISTS as HETZNER_LISTS
from omnikrux.infra.providers.oci import KIND as OCI_KIND
from tests.infra.conftest import NOW

TAGGED = {"owner": "platform", "service": "shop", "env": "dev"}
PROD = TAGGED | {"env": "prod"}


def aws(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    return Found(f"arn:aws:{type_}:eu-west-1:111122223333:{name}", name, type_, AWS_KIND.get(type_),
                 "111122223333", "eu-west-1", state, dict(tags), created, [], dict(facts or {}),
                 dict(props or {"Name": name}))  # fmt: skip


def az(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    return Found(f"/subscriptions/sub-1/resourcegroups/shop/providers/{type_}/{name}", name, type_,
                 AZURE_KIND.get(type_), "sub-1", "westeurope", state, dict(tags), created, [],
                 dict(facts or {}), {"resourceGroup": "shop", "properties": dict(props or {})})  # fmt: skip


def gcp(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    return Found(f"//{type_.split('/')[0]}/projects/p1/{name}", name, type_, GCP_KIND.get(type_),
                 "p1", "europe-west1", state, dict(tags), created, [], dict(facts or {}),
                 dict(props or {"name": name}))  # fmt: skip


def oci(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    return Found(f"ocid1.{type_.lower()}.oc1..{name}", name, type_, OCI_KIND.get(type_),
                 "ocid1.compartment.oc1..shop", "eu-frankfurt-1", state, dict(tags), created, [],
                 dict(facts or {}), dict(props or {"displayName": name}))  # fmt: skip


def hz(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    return Found(f"{type_.split(':')[1]}s/{name}", name, type_, {**dict(HETZNER_LISTS.values()), "hcloud:uploaded_certificate": "certificate"}.get(type_),
                 "Shop", "fsn1", state, dict(tags), created, [], dict(facts or {}),
                 dict(props or {"name": name}))  # fmt: skip


def do(name, type_, props=None, *, state=None, tags=TAGGED, facts=None, created=None) -> Found:
    kinds = {t: k for _, t, k, _ in DO_LISTS.values()} | {"spaces:bucket": "bucket"}
    return Found(f"do-{type_}/{name}", name, type_, kinds.get(type_), "Shop", "fra1", state, dict(tags),
                 created, [], dict(facts or {}), dict(props or {"name": name}))  # fmt: skip


def cf(name, type_, props=None, *, facts=None) -> Found:
    kind = {"cf:certificate": "certificate", "cf:zone": "dns", "r2:bucket": "bucket"}.get(type_)
    return Found(f"cf-{type_}/{name}", name, type_, kind, "Shop", "global", None, {}, None, [],
                 dict(facts or {}), dict(props or {"name": name}))  # fmt: skip


def pve(name, *, facts) -> Found:
    return Found(f"qemu/{name}", name, "pve:vm", "vm", "pve.lan:8006", "pve1", "running",
                 dict(TAGGED), None, [], facts, {"name": name})  # fmt: skip


def vc(name, *, facts) -> Found:
    return Found(f"vm/{name}", name, "vsphere:vm", "vm", "vc.lan", "Lab", "poweredOn",
                 dict(TAGGED), None, [], facts, {"name": name})  # fmt: skip


def provider_of(native_id: str) -> str:
    if native_id.startswith("vm/"):
        return "vsphere"
    if native_id.startswith("qemu/"):
        return "proxmox"
    if native_id.startswith("cf-"):
        return "cloudflare"
    if native_id.startswith("do-"):
        return "digitalocean"
    if not native_id.startswith(("arn:", "/", "ocid1.")):
        return "hetzner"
    return ("aws" if native_id.startswith("arn:") else "gcp" if native_id.startswith("//")
            else "oci" if native_id.startswith("ocid1.") else "azure")  # fmt: skip


G = "compute.googleapis.com/"
GSQL = "sqladmin.googleapis.com/Instance"
GKE = "container.googleapis.com/Cluster"
GBUCKET = "storage.googleapis.com/Bucket"
OLD_ENOUGH = NOW - timedelta(days=200)


def _sql(**ip) -> dict:
    return {"settings": {"ipConfiguration": ip}}


NSG = "microsoft.network/networksecuritygroups"
STORAGE = "microsoft.storage/storageaccounts"
PG = "microsoft.dbforpostgresql/flexibleservers"


def _nsg_rule(access: str, priority: int) -> dict:
    return {"name": f"{access}-all", "properties": {
        "direction": "Inbound", "access": access, "sourceAddressPrefix": "*",
        "destinationPortRange": "*", "priority": priority}}  # fmt: skip


def _listener(action: str) -> dict:
    return {"Type": "application",
            "Listeners": [{"Protocol": "HTTP", "Port": 80, "DefaultActions": [{"Type": action}]}]}  # fmt: skip


# rule id: [(fires on, passes on)], one pair per cloud the rule reads
CASES: dict[str, list[tuple[Found, Found]]] = {
    "open-admin-ports": [
        (aws("sg-ssh", "ec2:security-group", facts={"open_ports": [22]}),
         aws("sg-web", "ec2:security-group", facts={"open_ports": []})),
        (az("nsg-rdp", NSG, facts={"open_ports": [3389]}), az("nsg-closed", NSG, facts={"open_ports": []})),
    ],
    "all-ports-open": [
        (aws("sg-all", "ec2:security-group", {"IpPermissions": [
            {"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]}),
         aws("sg-https", "ec2:security-group", {"IpPermissions": [
             {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443,
              "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]})),
        (az("nsg-all", NSG, {"securityRules": [_nsg_rule("Allow", 200)]}),
         az("nsg-deny-first", NSG, {"securityRules": [_nsg_rule("Allow", 200), _nsg_rule("Deny", 100)]})),
        (az("nsg-lists", NSG, {"securityRules": [{"properties": {
            "direction": "Inbound", "access": "Allow", "protocol": "Tcp", "priority": 100,
            "sourceAddressPrefixes": ["0.0.0.0/0"], "destinationPortRanges": ["0-65535"]}}]}),
         az("nsg-udp", NSG, {"securityRules": [{"properties": {
             "direction": "Inbound", "access": "Allow", "protocol": "Udp", "priority": 100,
             "sourceAddressPrefix": "*", "destinationPortRange": "*"}}]})),
    ],
    "public-storage": [
        (aws("acme-public", "s3:bucket", facts={"public": True}),
         aws("acme-private", "s3:bucket", facts={"public": False})),
        (az("stpublic", STORAGE, facts={"public": True}), az("stprivate", STORAGE, facts={"public": False})),
    ],
    "unattached-disk": [
        (aws("vol-loose", "ec2:volume", state="available"), aws("vol-used", "ec2:volume", state="in-use")),
        (az("disk-loose", "microsoft.compute/disks", state="unattached"),
         az("disk-used", "microsoft.compute/disks", state="attached")),
    ],
    "stopped-vm-disks": [
        (aws("i-stopped", "ec2:instance", state="stopped", facts={"disks": 1}),
         aws("i-running", "ec2:instance", state="running", facts={"disks": 1})),
        (az("vm-parked", "microsoft.compute/virtualmachines", state="deallocated", facts={"disks": 2}),
         az("vm-busy", "microsoft.compute/virtualmachines", state="running", facts={"disks": 2})),
    ],
    "cert-expiring": [
        (aws("soon.acme.test", "acm:certificate", facts={"expires": (NOW + timedelta(days=9)).isoformat()}),
         aws("later.acme.test", "acm:certificate",
             facts={"expires": (NOW + timedelta(days=200)).isoformat()})),
        (az("soon-az", "microsoft.web/certificates", facts={"expires": (NOW + timedelta(days=2)).isoformat()}),
         az("later-az", "microsoft.web/certificates",
            facts={"expires": (NOW + timedelta(days=90)).isoformat()})),
    ],
    "kubernetes-api-open": [
        (aws("eks-open", "eks:cluster", {"resourcesVpcConfig": {
            "endpointPublicAccess": True, "publicAccessCidrs": ["0.0.0.0/0"]}}),
         aws("eks-private", "eks:cluster", {"resourcesVpcConfig": {"endpointPublicAccess": False}})),
        (az("aks-open", "microsoft.containerservice/managedclusters", {"enableRBAC": True}),
         az("aks-private", "microsoft.containerservice/managedclusters",
            {"enableRBAC": True, "apiServerAccessProfile": {"enablePrivateCluster": True}})),
    ],
    "no-owner-tag": [
        (aws("i-orphan", "ec2:instance", state="running", tags={"service": "shop", "env": "dev"}),
         aws("i-owned", "ec2:instance", state="running")),
        (az("disk-orphan", "microsoft.compute/disks", state="attached", tags={"service": "shop", "env": "dev"}),
         az("disk-owned", "microsoft.compute/disks", state="attached")),
    ],
    "no-service-tag": [
        (az("vm-nameless", "microsoft.compute/virtualmachines", state="running",
            tags={"owner": "platform", "env": "dev"}),
         az("vm-named", "microsoft.compute/virtualmachines", state="running")),
        (aws("i-nameless", "ec2:instance", state="running", tags={"owner": "platform", "env": "dev"}),
         aws("i-named", "ec2:instance", state="running")),
    ],
    "no-env-tag": [
        (aws("vol-anywhere", "ec2:volume", state="in-use", tags={"owner": "platform", "service": "shop"}),
         aws("vol-somewhere", "ec2:volume", state="in-use")),
        (az("disk-anywhere", "microsoft.compute/disks", state="attached", tags={"owner": "platform", "service": "shop"}),
         az("disk-somewhere", "microsoft.compute/disks", state="attached")),
    ],
    "old-snapshot": [
        (aws("snap-old", "ec2:snapshot", created=NOW - timedelta(days=200)),
         aws("snap-new", "ec2:snapshot", created=NOW - timedelta(days=5))),
        (az("snap-old-az", "microsoft.compute/snapshots", created=NOW - timedelta(days=400)),
         az("snap-new-az", "microsoft.compute/snapshots", created=NOW - timedelta(days=1))),
    ],
    "idle-ip": [
        (aws("eip-idle", "ec2:elastic-ip", state="unattached"), aws("eip-used", "ec2:elastic-ip", state="in-use")),
        (az("pip-idle", "microsoft.network/publicipaddresses", {"ipAddress": "203.0.113.9"}),
         az("pip-used", "microsoft.network/publicipaddresses", {"ipConfiguration": {"id": "nic"}})),
    ],
    "aws-rds-public": [
        (aws("db-open", "rds:db", {"PubliclyAccessible": True}), aws("db-inside", "rds:db", {"PubliclyAccessible": False})),
    ],
    "aws-rds-unencrypted": [
        (aws("db-clear", "rds:db", {"StorageEncrypted": False}), aws("db-sealed", "rds:cluster", {"StorageEncrypted": True})),
    ],
    "aws-rds-no-backups": [
        (aws("db-nobackup", "rds:db", {"BackupRetentionPeriod": 0}),
         aws("db-backed", "rds:db", {"BackupRetentionPeriod": 7})),
    ],
    "aws-rds-single-az": [
        (aws("db-onezone", "rds:db", {"MultiAZ": False}, tags=PROD), aws("db-twozones", "rds:db", {"MultiAZ": True}, tags=PROD)),
    ],
    "aws-rds-deletion-protection": [
        (aws("db-deletable", "rds:db", {"DeletionProtection": False}, tags=PROD),
         aws("db-guarded", "rds:db", {"DeletionProtection": True}, tags=PROD)),
    ],
    "aws-rds-minor-upgrade": [
        (aws("db-frozen", "rds:db", {"AutoMinorVersionUpgrade": False}),
         aws("db-patched", "rds:db", {"AutoMinorVersionUpgrade": True})),
    ],
    "aws-ebs-unencrypted": [
        (aws("vol-clear", "ec2:volume", {"Encrypted": False}, state="in-use"),
         aws("vol-sealed", "ec2:volume", {"Encrypted": True}, state="in-use")),
    ],
    "aws-ebs-gp2": [
        (aws("vol-gp2", "ec2:volume", {"VolumeType": "gp2"}, state="in-use"),
         aws("vol-gp3", "ec2:volume", {"VolumeType": "gp3"}, state="in-use")),
    ],
    "aws-snapshot-unencrypted": [
        (aws("snap-clear", "ec2:snapshot", {"Encrypted": False}), aws("snap-sealed", "ec2:snapshot", {"Encrypted": True})),
    ],
    "aws-lb-http": [
        (aws("alb-http", "elasticloadbalancing:loadbalancer", _listener("fixed-response")),
         aws("alb-redirect", "elasticloadbalancing:loadbalancer", _listener("redirect"))),
    ],
    "aws-lambda-old-runtime": [
        (aws("fn-old", "lambda:function", {"Runtime": "python3.8"}), aws("fn-new", "lambda:function", {"Runtime": "python3.12"})),
    ],
    "aws-ecr-scan-on-push": [
        (aws("repo-unscanned", "ecr:repository", {"imageScanningConfiguration": {"scanOnPush": False}}),
         aws("repo-scanned", "ecr:repository", {"imageScanningConfiguration": {"scanOnPush": True}})),
    ],
    "aws-ecr-mutable-tags": [
        (aws("repo-mutable", "ecr:repository", {"imageTagMutability": "MUTABLE"}),
         aws("repo-immutable", "ecr:repository", {"imageTagMutability": "IMMUTABLE"})),
    ],
    "aws-elasticache-encryption": [
        (aws("cache-clear", "elasticache:cluster", {"AtRestEncryptionEnabled": False, "TransitEncryptionEnabled": True}),
         aws("cache-sealed", "elasticache:cluster",
             {"AtRestEncryptionEnabled": True, "TransitEncryptionEnabled": True})),
    ],
    "aws-secret-no-rotation": [
        (aws("db-password", "secretsmanager:secret", {"Name": "db-password"}),
         aws("api-key", "secretsmanager:secret", {"Name": "api-key", "RotationEnabled": True})),
    ],
    "aws-logs-no-retention": [
        (aws("/app/forever", "logs:log-group", {"logGroupName": "/app/forever"}),
         aws("/app/month", "logs:log-group", {"logGroupName": "/app/month", "retentionInDays": 30})),
    ],
    "aws-efs-unencrypted": [
        (aws("fs-clear", "elasticfilesystem:file-system", {"Encrypted": False}),
         aws("fs-sealed", "elasticfilesystem:file-system", {"Encrypted": True})),
    ],
    "aws-cloudfront-http": [
        (aws("cdn-http", "cloudfront:distribution", {"DefaultCacheBehavior": {"ViewerProtocolPolicy": "allow-all"}}),
         aws("cdn-https", "cloudfront:distribution",
             {"DefaultCacheBehavior": {"ViewerProtocolPolicy": "redirect-to-https"}})),
    ],
    "aws-eks-logging": [
        (aws("eks-quiet", "eks:cluster", {"logging": {"clusterLogging": [{"types": ["api"], "enabled": False}]}}),
         aws("eks-logged", "eks:cluster",
             {"logging": {"clusterLogging": [{"types": ["api", "audit"], "enabled": True}]}})),
    ],
    "azure-storage-http": [
        (az("sthttp", STORAGE, {"supportsHttpsTrafficOnly": False}), az("sthttps", STORAGE, {"supportsHttpsTrafficOnly": True})),
    ],
    "azure-storage-tls": [
        (az("sttls10", STORAGE, {"minimumTlsVersion": "TLS1_0"}), az("sttls12", STORAGE, {"minimumTlsVersion": "TLS1_2"})),
    ],
    "azure-db-public-network": [
        (az("sql-open", "microsoft.sql/servers", {"publicNetworkAccess": "Enabled"}),
         az("sql-closed", "microsoft.sql/servers", {"publicNetworkAccess": "Disabled"})),
    ],
    "azure-db-no-ha": [
        (az("pg-single", PG, {"highAvailability": {"mode": "Disabled"}}, tags=PROD),
         az("pg-ha", PG, {"highAvailability": {"mode": "ZoneRedundant"}}, tags=PROD)),
    ],
    "azure-db-short-backups": [
        (az("pg-3days", PG, {"backup": {"backupRetentionDays": 3}}), az("pg-14days", PG, {"backup": {"backupRetentionDays": 14}})),
    ],
    "azure-vm-stopped-billed": [
        (az("vm-stopped", "microsoft.compute/virtualmachines", state="stopped"),
         az("vm-deallocated", "microsoft.compute/virtualmachines", state="deallocated")),
    ],
    "azure-keyvault-purge": [
        (az("kv-purgeable", "microsoft.keyvault/vaults", {"enableSoftDelete": True}),
         az("kv-protected", "microsoft.keyvault/vaults", {"enablePurgeProtection": True})),
    ],
    "azure-app-https": [
        (az("app-http", "microsoft.web/sites", {"httpsOnly": False}), az("app-https", "microsoft.web/sites", {"httpsOnly": True})),
    ],
    "azure-aks-rbac": [
        (az("aks-norbac", "microsoft.containerservice/managedclusters", {"enableRBAC": False}),
         az("aks-rbac", "microsoft.containerservice/managedclusters", {"enableRBAC": True})),
    ],
    "azure-redis-non-ssl": [
        (az("redis-plain", "microsoft.cache/redis", {"enableNonSslPort": True}),
         az("redis-tls", "microsoft.cache/redis", {"enableNonSslPort": False})),
    ],
    "azure-acr-admin": [
        (az("acradmin", "microsoft.containerregistry/registries", {"adminUserEnabled": True}),
         az("acrroles", "microsoft.containerregistry/registries", {"adminUserEnabled": False})),
    ],
}  # fmt: skip


PROD_ONLY = {"tags": PROD}
# Google Cloud and OCI: their pairs of the rules every cloud shares, then their own rules
for _rule, _pairs in {
    "open-admin-ports": [
        (
            gcp("fw-ssh", G + "Firewall", facts={"open_ports": [22]}),
            gcp("fw-web", G + "Firewall", facts={"open_ports": []}),
        ),
        (
            oci("sl-ssh", "SecurityList", facts={"open_ports": [22]}),
            oci("sl-web", "SecurityList", facts={"open_ports": []}),
        ),
    ],
    "all-ports-open": [
        (
            gcp(
                "fw-all",
                G + "Firewall",
                {"sourceRanges": ["0.0.0.0/0"], "allowed": [{"IPProtocol": "all"}]},
            ),
            gcp(
                "fw-https",
                G + "Firewall",
                {
                    "sourceRanges": ["0.0.0.0/0"],
                    "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}],
                },
            ),
        ),
        (
            oci(
                "sl-all",
                "SecurityList",
                {"ingressSecurityRules": [{"source": "0.0.0.0/0", "protocol": "all"}]},
            ),
            oci(
                "sl-inside",
                "SecurityList",
                {"ingressSecurityRules": [{"source": "10.0.0.0/16", "protocol": "all"}]},
            ),
        ),
    ],
    "public-storage": [
        (
            gcp("gcs-public", GBUCKET, facts={"public": True}),
            gcp("gcs-private", GBUCKET, facts={"public": False}),
        ),
        (
            oci("os-public", "Bucket", facts={"public": True}),
            oci("os-private", "Bucket", facts={"public": False}),
        ),
    ],
    "unattached-disk": [
        (
            gcp("pd-loose", G + "Disk", state="unattached"),
            gcp("pd-used", G + "Disk", state="ready"),
        ),
        (
            oci("bv-loose", "Volume", state="unattached"),
            oci("bv-used", "Volume", state="available"),
        ),
    ],
    "stopped-vm-disks": [
        (
            gcp("gce-stopped", G + "Instance", state="stopped", facts={"disks": 1}),
            gcp("gce-running", G + "Instance", state="running", facts={"disks": 1}),
        ),
        (
            oci("vm-stopped", "Instance", state="stopped"),
            oci("vm-running", "Instance", state="running"),
        ),
    ],
    "cert-expiring": [
        (
            gcp(
                "soon-gcp",
                "certificatemanager.googleapis.com/Certificate",
                facts={"expires": (NOW + timedelta(days=5)).isoformat()},
            ),
            gcp(
                "later-gcp",
                "certificatemanager.googleapis.com/Certificate",
                facts={"expires": (NOW + timedelta(days=120)).isoformat()},
            ),
        ),
    ],
    "kubernetes-api-open": [
        (
            gcp("gke-open", GKE, {"masterAuthorizedNetworksConfig": {"enabled": False}}),
            gcp(
                "gke-limited",
                GKE,
                {
                    "masterAuthorizedNetworksConfig": {
                        "enabled": True,
                        "cidrBlocks": [{"cidrBlock": "203.0.113.0/24"}],
                    }
                },
            ),
        ),
        (
            oci("oke-open", "ClustersCluster", {"endpointConfig": {"isPublicIpEnabled": True}}),
            oci(
                "oke-guarded",
                "ClustersCluster",
                {"endpointConfig": {"isPublicIpEnabled": True, "nsgIds": ["ocid1.nsg"]}},
            ),
        ),
    ],
    "no-owner-tag": [
        (
            gcp("pd-orphan", G + "Disk", state="ready", tags={"service": "shop", "env": "dev"}),
            gcp("pd-owned", G + "Disk", state="ready"),
        ),
        (
            oci("bv-orphan", "Volume", state="available", tags={"service": "shop", "env": "dev"}),
            oci("bv-owned", "Volume", state="available"),
        ),
    ],
    "no-service-tag": [
        (
            gcp(
                "gce-nameless",
                G + "Instance",
                state="running",
                tags={"owner": "platform", "env": "dev"},
            ),
            gcp("gce-named", G + "Instance", state="running"),
        ),
        (
            oci(
                "vm-nameless", "Instance", state="running", tags={"owner": "platform", "env": "dev"}
            ),
            oci("vm-named", "Instance", state="running"),
        ),
    ],
    "no-env-tag": [
        (
            gcp("gcs-anywhere", GBUCKET, tags={"owner": "platform", "service": "shop"}),
            gcp("gcs-somewhere", GBUCKET),
        ),
        (
            oci("os-anywhere", "Bucket", tags={"owner": "platform", "service": "shop"}),
            oci("os-somewhere", "Bucket"),
        ),
    ],
    "old-snapshot": [
        (
            gcp("snap-old", G + "Snapshot", created=OLD_ENOUGH),
            gcp("snap-new", G + "Snapshot", created=NOW - timedelta(days=3)),
        ),
        (
            oci("backup-old", "VolumeBackup", created=OLD_ENOUGH),
            oci("backup-new", "VolumeBackup", created=NOW - timedelta(days=3)),
        ),
    ],
    "idle-ip": [
        (
            gcp("ip-idle", G + "Address", {"status": "RESERVED", "addressType": "EXTERNAL"}),
            gcp("ip-used", G + "Address", {"status": "IN_USE", "addressType": "EXTERNAL"}),
        ),
    ],
    "gcp-sql-open": [
        (
            gcp(
                "sql-open",
                GSQL,
                _sql(ipv4Enabled=True, authorizedNetworks=[{"value": "0.0.0.0/0"}]),
            ),
            gcp(
                "sql-office",
                GSQL,
                _sql(ipv4Enabled=True, authorizedNetworks=[{"value": "203.0.113.4/32"}]),
            ),
        ),
    ],
    "gcp-sql-public-ip": [
        (
            gcp("sql-public", GSQL, _sql(ipv4Enabled=True)),
            gcp("sql-private", GSQL, _sql(ipv4Enabled=False)),
        ),
    ],
    "gcp-sql-no-backups": [
        (
            gcp("sql-nobackup", GSQL, {"settings": {"backupConfiguration": {"enabled": False}}}),
            gcp("sql-backup", GSQL, {"settings": {"backupConfiguration": {"enabled": True}}}),
        ),
    ],
    "gcp-sql-plain": [
        (
            gcp("sql-plain", GSQL, _sql(sslMode="ALLOW_UNENCRYPTED_AND_ENCRYPTED")),
            gcp("sql-tls", GSQL, _sql(sslMode="ENCRYPTED_ONLY")),
        ),
    ],
    "gcp-sql-zonal": [
        (
            gcp("sql-zonal", GSQL, {"settings": {"availabilityType": "ZONAL"}}, **PROD_ONLY),
            gcp("sql-regional", GSQL, {"settings": {"availabilityType": "REGIONAL"}}, **PROD_ONLY),
        ),
    ],
    "gcp-sql-deletion-protection": [
        (
            gcp("sql-deletable", GSQL, {"settings": {"tier": "db-custom-2-7680"}}, **PROD_ONLY),
            gcp(
                "sql-protected",
                GSQL,
                {"settings": {"deletionProtectionEnabled": True}},
                **PROD_ONLY,
            ),
        ),
    ],
    "gcp-bucket-object-acls": [
        (
            gcp(
                "gcs-acls",
                GBUCKET,
                {"iamConfiguration": {"uniformBucketLevelAccess": {"enabled": False}}},
            ),
            gcp(
                "gcs-uniform",
                GBUCKET,
                {"iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}}},
            ),
        ),
    ],
    "gcp-vm-default-account": [
        (
            gcp(
                "gce-default",
                G + "Instance",
                {
                    "serviceAccounts": [
                        {
                            "email": "123-compute@developer.gserviceaccount.com",
                            "scopes": ["https://www.googleapis.com/auth/cloud-platform"],
                        }
                    ]
                },
            ),
            gcp(
                "gce-own",
                G + "Instance",
                {
                    "serviceAccounts": [
                        {
                            "email": "shop@p1.iam.gserviceaccount.com",
                            "scopes": ["https://www.googleapis.com/auth/cloud-platform"],
                        }
                    ]
                },
            ),
        ),
    ],
    "gcp-vm-serial-port": [
        (
            gcp(
                "gce-serial",
                G + "Instance",
                {"metadata": {"items": [{"key": "serial-port-enable", "value": "TRUE"}]}},
            ),
            gcp(
                "gce-oslogin",
                G + "Instance",
                {"metadata": {"items": [{"key": "enable-oslogin", "value": "TRUE"}]}},
            ),
        ),
    ],
    "gcp-gke-legacy-abac": [
        (
            gcp("gke-abac", GKE, {"legacyAbac": {"enabled": True}}),
            gcp("gke-rbac", GKE, {"legacyAbac": {}}),
        ),
    ],
    "gcp-gke-auto-upgrade": [
        (
            gcp("gke-pinned", GKE, {"nodePools": [{"management": {"autoUpgrade": False}}]}),
            gcp("gke-upgrading", GKE, {"nodePools": [{"management": {"autoUpgrade": True}}]}),
        ),
    ],
    "oci-adb-public": [
        (
            oci("adb-open", "AutonomousDatabase", {"dbWorkload": "OLTP"}),
            oci("adb-private", "AutonomousDatabase", {"privateEndpoint": "adb.private.example"}),
        ),
    ],
    "oci-mysql-no-backups": [
        (
            oci("mysql-nobackup", "MysqlDbSystem", {"backupPolicy": {"isEnabled": False}}),
            oci("mysql-backup", "MysqlDbSystem", {"backupPolicy": {"isEnabled": True}}),
        ),
    ],
    "oci-db-no-ha": [
        (
            oci("mysql-single", "MysqlDbSystem", {"isHighlyAvailable": False}, **PROD_ONLY),
            oci("mysql-ha", "MysqlDbSystem", {"isHighlyAvailable": True}, **PROD_ONLY),
        ),
        (
            oci("db-one", "DbSystem", {"nodeCount": 1}, **PROD_ONLY),
            oci("db-two", "DbSystem", {"nodeCount": 2}, **PROD_ONLY),
        ),
    ],
    "oci-mysql-deletion-protection": [
        (
            oci(
                "mysql-deletable",
                "MysqlDbSystem",
                {"deletionPolicy": {"isDeleteProtected": False}},
                **PROD_ONLY,
            ),
            oci(
                "mysql-protected",
                "MysqlDbSystem",
                {"deletionPolicy": {"isDeleteProtected": True}},
                **PROD_ONLY,
            ),
        ),
    ],
    "oci-vm-legacy-metadata": [
        (
            oci(
                "vm-imds1",
                "Instance",
                {"instanceOptions": {"areLegacyImdsEndpointsDisabled": False}},
            ),
            oci(
                "vm-imds2",
                "Instance",
                {"instanceOptions": {"areLegacyImdsEndpointsDisabled": True}},
            ),
        ),
    ],
    "oci-vm-transit-encryption": [
        (
            oci(
                "vm-plain", "Instance", {"launchOptions": {"isPvEncryptionInTransitEnabled": False}}
            ),
            oci(
                "vm-sealed", "Instance", {"launchOptions": {"isPvEncryptionInTransitEnabled": True}}
            ),
        ),
    ],
}.items():
    CASES.setdefault(_rule, []).extend(_pairs)


def _open(*ports):
    return {"rules": [{"direction": "in", "protocol": "tcp", "port": p,
                       "source_ips": ["0.0.0.0/0"]} for p in ports]}  # fmt: skip


# Hetzner's pairs of the rules it shares
for _rule, _pair in {
    "open-admin-ports": (hz("ssh", "hcloud:firewall", facts={"open_ports": [22]}),
                         hz("web", "hcloud:firewall", facts={"open_ports": []})),
    "all-ports-open": (hz("all", "hcloud:firewall", _open("any")),
                       hz("https", "hcloud:firewall", _open("443"))),
    "unattached-disk": (hz("loose", "hcloud:volume", state="unattached"),
                        hz("used", "hcloud:volume", state="available")),
    "cert-expiring": (
        hz("soon", "hcloud:certificate", facts={"expires": (NOW + timedelta(days=3)).isoformat()}),
        hz("later", "hcloud:uploaded_certificate",
           facts={"expires": (NOW + timedelta(days=90)).isoformat()})),
    "no-owner-tag": (hz("orphan", "hcloud:server", state="running",
                        tags={"service": "shop", "env": "dev"}),
                     hz("owned", "hcloud:server", state="running")),
    "no-service-tag": (hz("nameless", "hcloud:server", state="running",
                          tags={"owner": "platform", "env": "dev"}),
                       hz("named", "hcloud:server", state="running")),
    "no-env-tag": (hz("anywhere", "hcloud:volume", state="available",
                      tags={"owner": "platform", "service": "shop"}),
                   hz("somewhere", "hcloud:volume", state="available")),
    "old-snapshot": (hz("old", "hcloud:image", created=OLD_ENOUGH),
                     hz("new", "hcloud:image", created=NOW - timedelta(days=3))),
    "idle-ip": (hz("idle", "hcloud:floating_ip", state="unattached"),
                hz("used", "hcloud:primary_ip", state="assigned")),
}.items():  # fmt: skip
    CASES[_rule].append(_pair)


def _open_do(ports):
    return {"inbound_rules": [{"protocol": "tcp", "ports": ports,
                               "sources": {"addresses": ["0.0.0.0/0"]}}]}  # fmt: skip


# DigitalOcean's pairs of the rules it shares
for _rule, _pair in {
    "open-admin-ports": (do("ssh", "do:firewall", facts={"open_ports": [22]}),
                         do("web", "do:firewall", facts={"open_ports": []})),
    "all-ports-open": (do("all", "do:firewall", _open_do("0")), do("https", "do:firewall", _open_do("443"))),
    "public-storage": (do("open", "spaces:bucket", facts={"public": True}),
                       do("closed", "spaces:bucket", facts={"public": False})),
    "unattached-disk": (do("loose", "do:volume", state="unattached"),
                        do("used", "do:volume", state="attached")),
    "cert-expiring": (
        do("soon", "do:certificate", facts={"expires": (NOW + timedelta(days=3)).isoformat()}),
        do("later", "do:uploaded_certificate", facts={"expires": (NOW + timedelta(days=90)).isoformat()})),
    "no-owner-tag": (do("orphan", "do:droplet", state="active", tags={"service": "shop", "env": "dev"}),
                     do("owned", "do:droplet", state="active")),
    "no-service-tag": (do("nameless", "do:droplet", state="active", tags={"owner": "platform", "env": "dev"}),
                       do("named", "do:droplet", state="active")),
    "no-env-tag": (do("anywhere", "do:volume", state="attached", tags={"owner": "platform", "service": "shop"}),
                   do("somewhere", "do:volume", state="attached")),
    "old-snapshot": (do("old", "do:snapshot", created=OLD_ENOUGH),
                     do("new", "do:snapshot", created=NOW - timedelta(days=3))),
    "idle-ip": (do("idle", "do:reserved_ip", state="unattached"),
                do("used", "do:reserved_ip", state="assigned")),
}.items():  # fmt: skip
    CASES[_rule].append(_pair)


# Cloudflare's pairs of the rules it shares, and its own
for _rule, _pair in {
    "public-storage": (cf("open", "r2:bucket", facts={"public": True}),
                       cf("closed", "r2:bucket", facts={"public": False})),
    "cert-expiring": (cf("soon", "cf:certificate", facts={"expires": (NOW + timedelta(days=3)).isoformat()}),
                      cf("later", "cf:certificate", facts={"expires": (NOW + timedelta(days=90)).isoformat()})),
    "dnssec-off": (cf("plain.test", "cf:zone", facts={"dnssec": "disabled"}),
                   cf("signed.test", "cf:zone", facts={"dnssec": "active"})),
}.items():  # fmt: skip
    CASES.setdefault(_rule, []).append(_pair)


# Proxmox has only its own two rules
CASES["pve-firewall-off"] = [(pve("open", facts={"firewall_off": ["vmbr0"]}),
                              pve("walled", facts={"firewall_off": []}))]  # fmt: skip
CASES["pve-no-backup"] = [(pve("lost", facts={"backed_up": False}),
                           pve("kept", facts={"backed_up": True}))]  # fmt: skip

CASES["vsphere-old-snapshot"] = [(vc("stale", facts={"snapshot_days": 30}),
                                  vc("fresh", facts={"snapshot_days": 2}))]  # fmt: skip
CASES["vsphere-long-off"] = [(vc("asleep", facts={"long_off": True}),
                              vc("awake", facts={"long_off": False}))]  # fmt: skip


def estate(provider: str) -> list[Found]:
    """Every case of one cloud, as its reader would list them."""
    out = []
    for pairs in CASES.values():
        for pair in pairs:
            out += [f for f in pair if provider_of(f.native_id) == provider]
    return out


def stored(found: Found, account_id: str = "acct") -> tuple[Resource, dict]:
    """The row and document the sync keeps for `found`."""
    provider = provider_of(found.native_id)
    row = Resource(
        id=rules.resource_id(account_id, found.native_id), account_id=account_id,
        provider=provider, native_id=found.native_id, name=found.name, type=found.type,
        kind=found.kind, scope=found.scope, region=found.region, state=found.state,
        tags=found.tags, facts=found.facts, created_at=found.created_at, last_seen=NOW,
        service=rules.tag(found.tags, rules.SERVICE_TAGS),
        environment=rules.tag(found.tags, rules.ENV_TAGS),
        looks=rules.looks(found.kind, found.state, found.tags, found.facts, NOW, found.type),
        ownership=found.ownership or "codable",
    )  # fmt: skip
    return row, redact(found.props)
