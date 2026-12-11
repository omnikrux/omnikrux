"""A seeded fake Google Cloud estate: three projects (a shared VPC host and two that use it) and
one the read login may not search. Served by `tests/fakecloud.py`'s Cloud Asset routes."""

SECRET = "G00gleSeeded4417"
PROD, DEV, HOST, LOCKED = "shop-prod-1", "shop-dev-1", "net-host-1", "locked-away"
API = "https://www.googleapis.com/compute/v1"
C = "compute.googleapis.com/"


def compute(project: str, where: str, kind: str, name: str) -> str:
    return f"//compute.googleapis.com/projects/{project}/{where}/{kind}/{name}"


def link(name: str) -> str:
    """The self link of an asset name."""
    return API + "/" + name.split("/", 3)[3]


VPC = compute(HOST, "global", "networks", "shared-vpc")
PROD_NET = compute(HOST, "regions/us-central1", "subnetworks", "prod-subnet")
DEV_NET = compute(HOST, "regions/us-central1", "subnetworks", "dev-subnet")
SSH = compute(HOST, "global", "firewalls", "allow-ssh")
WEB = compute(PROD, "zones/us-central1-a", "instances", "web")
BOOT = compute(PROD, "zones/us-central1-a", "disks", "web")
DATA = compute(PROD, "zones/us-central1-a", "disks", "web-data")
OLD = compute(PROD, "zones/us-central1-a", "disks", "old-disk")
GKE = f"//container.googleapis.com/projects/{PROD}/locations/us-central1/clusters/shop-gke"
POOL = GKE + "/nodePools/default-pool"
NODE = compute(PROD, "zones/us-central1-a", "instances", "gke-shop-gke-default-pool-1a2b")
SQL = f"//cloudsql.googleapis.com/projects/{PROD}/instances/orders-db"
ASSETS = "//storage.googleapis.com/shop-assets"
SHOP = {"service": "shop", "env": "prod"}


def estate(cloud) -> None:
    g = cloud.gcp

    def add(project, type_, name, doc=None, **more):
        return g.add_asset(project, type_, name, doc, **more)

    # the host project: one shared VPC the other two use
    add(HOST, C + "Network", VPC, {"name": "shared-vpc", "autoCreateSubnetworks": False})
    for net, cidr in ((PROD_NET, "10.10.0.0/20"), (DEV_NET, "10.20.0.0/20")):
        add(HOST, C + "Subnetwork", net, {"name": net.rsplit("/", 1)[1], "network": link(VPC),
            "ipCidrRange": cidr, "region": f"{API}/projects/{HOST}/regions/us-central1"},
            location="us-central1")  # fmt: skip
    add(HOST, C + "Firewall", SSH, {"name": "allow-ssh", "network": link(VPC),
        "direction": "INGRESS", "sourceRanges": ["0.0.0.0/0"], "targetTags": ["ssh"],
        "allowed": [{"IPProtocol": "tcp", "ports": ["22"]}]})  # fmt: skip
    add(
        HOST,
        C + "Router",
        compute(HOST, "regions/us-central1", "routers", "nat-router"),
        {"name": "nat-router", "network": link(VPC)},
        location="us-central1",
    )
    add(HOST, "dns.googleapis.com/ManagedZone",
        f"//dns.googleapis.com/projects/{HOST}/managedZones/shop-zone",
        {"name": "shop-zone", "dnsName": "shop.example."})  # fmt: skip

    # the production project
    nic = {"network": link(VPC), "subnetwork": link(PROD_NET), "networkIP": "10.10.0.2",
           "accessConfigs": [{"natIP": "34.1.2.3"}]}  # fmt: skip
    add(PROD, C + "Instance", WEB, {
        "name": "web", "status": "RUNNING", "labels": SHOP,
        "machineType": f"{API}/projects/{PROD}/zones/us-central1-a/machineTypes/e2-medium",
        "disks": [{"boot": True, "source": link(BOOT)}, {"source": link(DATA)}],
        "networkInterfaces": [nic], "tags": {"items": ["ssh"]},
        "metadata": {"items": [{"key": "startup-script", "value": f"export DB_PASSWORD={SECRET}"},
                               {"key": "db-password", "value": SECRET},
                               {"key": "enable-oslogin", "value": "TRUE"}]},
    }, location="us-central1-a", state="RUNNING", labels=SHOP,
        additionalAttributes={"internalIPs": ["10.10.0.2"], "externalIPs": ["34.1.2.3"]})  # fmt: skip
    for disk, size in ((BOOT, "10"), (DATA, "100")):
        add(PROD, C + "Disk", disk, {"name": disk.rsplit("/", 1)[1], "sizeGb": size,
            "type": f"{API}/projects/{PROD}/zones/us-central1-a/diskTypes/pd-balanced",
            "users": [link(WEB)]}, location="us-central1-a", labels=SHOP)  # fmt: skip
    add(PROD, C + "Disk", OLD, {"name": "old-disk", "sizeGb": "50"}, location="us-central1-a")
    add(PROD, "sqladmin.googleapis.com/Instance", SQL, {
        "name": "orders-db", "databaseVersion": "POSTGRES_16", "state": "RUNNABLE",
        "settings": {"tier": "db-custom-2-7680", "availabilityType": "REGIONAL",
                     "dataDiskSizeGb": "20", "ipConfiguration": {"ipv4Enabled": False,
                     "privateNetwork": f"projects/{HOST}/global/networks/shared-vpc"},
                     "backupConfiguration": {"enabled": True}},
        "ipAddresses": [{"ipAddress": "10.10.0.9"}],
    }, location="us-central1", labels=SHOP)  # fmt: skip
    add(
        PROD,
        "storage.googleapis.com/Bucket",
        ASSETS,
        {"name": "shop-assets"},
        location="us",
        labels=SHOP,
    )
    g.public.add(ASSETS)
    add(PROD, "storage.googleapis.com/Bucket", "//storage.googleapis.com/shop-logs",
        {"name": "shop-logs", "iamConfiguration": {"publicAccessPrevention": "enforced"}},
        location="us", labels=SHOP)  # fmt: skip
    g.public.add("//storage.googleapis.com/shop-logs")  # granted, but enforced keeps it private
    add(PROD, "container.googleapis.com/Cluster", GKE, {
        "name": "shop-gke", "currentMasterVersion": "1.31.2-gke.100", "currentNodeCount": 3,
        "network": f"projects/{HOST}/global/networks/shared-vpc",
        "nodePools": [{"name": "default-pool", "config": {"machineType": "e2-standard-4"}}],
        "masterAuth": {"clientKey": SECRET, "clusterCaCertificate": "Y2E="},
    }, location="us-central1", labels=SHOP)  # fmt: skip
    add(PROD, "container.googleapis.com/NodePool", POOL, {
        "name": "default-pool", "selfLink": f"https://container.googleapis.com/v1/projects/{PROD}/locations/us-central1/clusters/shop-gke/nodePools/default-pool",
        "config": {"machineType": "e2-standard-4", "metadata": {"secret-key": SECRET}},
        "initialNodeCount": 3, "autoscaling": {"minNodeCount": 1, "maxNodeCount": 5},
    }, location="us-central1")  # fmt: skip
    add(
        PROD,
        C + "Instance",
        NODE,
        {"name": NODE.rsplit("/", 1)[1], "status": "RUNNING"},
        location="us-central1-a",
        labels={"goog-k8s-cluster-name": "shop-gke"},
    )
    add(
        PROD,
        "iam.googleapis.com/ServiceAccount",
        f"//iam.googleapis.com/projects/{PROD}/serviceAccounts/1234567890-compute@developer.gserviceaccount.com",
    )
    add(
        PROD,
        "iam.googleapis.com/ServiceAccount",
        f"//iam.googleapis.com/projects/{PROD}/serviceAccounts/shop-app@{PROD}.iam.gserviceaccount.com",
    )
    lb = compute(PROD, "global", "forwardingRules", "shop-https")
    add(PROD, C + "GlobalForwardingRule", lb, {"loadBalancingScheme": "EXTERNAL_MANAGED",
        "IPAddress": "34.120.0.1", "portRange": "443-443",
        "target": link(compute(PROD, "global", "targetHttpsProxies", "shop-proxy"))})  # fmt: skip
    for kind, type_ in (("backendServices", "BackendService"), ("healthChecks", "HealthCheck"),
                        ("urlMaps", "UrlMap"), ("targetHttpsProxies", "TargetHttpsProxy")):  # fmt: skip
        add(PROD, C + type_, compute(PROD, "global", kind, f"shop-{type_.lower()}"))
    add(
        PROD,
        C + "SslCertificate",
        compute(PROD, "global", "sslCertificates", "shop-cert"),
        {"expireTime": "2026-12-20T00:00:00Z", "subjectAlternativeNames": ["shop.example"]},
    )
    add(PROD, "run.googleapis.com/Service",
        f"//run.googleapis.com/projects/{PROD}/locations/us-central1/services/api",
        {"spec": {"template": {"spec": {"containers": [
            {"env": [{"name": "DB_PASSWORD", "value": SECRET}]}]}}}},
        location="us-central1", labels=SHOP)  # fmt: skip
    add(
        PROD,
        "cloudfunctions.googleapis.com/CloudFunction",
        f"//cloudfunctions.googleapis.com/projects/{PROD}/locations/us-central1/functions/hook",
        {"environmentVariables": {"TOKEN": SECRET}},
        location="us-central1",
    )
    add(
        PROD,
        "pubsub.googleapis.com/Topic",
        f"//pubsub.googleapis.com/projects/{PROD}/topics/orders",
        labels={"managed-by-cnrm": "true"},
    )
    add(
        PROD,
        "pubsub.googleapis.com/Subscription",
        f"//pubsub.googleapis.com/projects/{PROD}/subscriptions/orders-worker",
    )
    ring = f"//cloudkms.googleapis.com/projects/{PROD}/locations/global/keyRings/shop"
    add(PROD, "cloudkms.googleapis.com/KeyRing", ring)
    add(PROD, "cloudkms.googleapis.com/CryptoKey", ring + "/cryptoKeys/data")
    add(
        PROD,
        "secretmanager.googleapis.com/Secret",
        f"//secretmanager.googleapis.com/projects/{PROD}/secrets/db",
    )
    add(
        PROD,
        "artifactregistry.googleapis.com/Repository",
        f"//artifactregistry.googleapis.com/projects/{PROD}/locations/us-central1/repositories/images",
        location="us-central1",
    )
    add(
        PROD,
        "bigquery.googleapis.com/Dataset",
        f"//bigquery.googleapis.com/projects/{PROD}/datasets/sales",
        location="US",
    )
    add(
        PROD,
        "redis.googleapis.com/Instance",
        f"//redis.googleapis.com/projects/{PROD}/locations/us-central1/instances/cache",
        location="us-central1",
    )
    add(
        PROD,
        "logging.googleapis.com/LogSink",
        f"//logging.googleapis.com/projects/{PROD}/sinks/audit",
    )
    add(
        PROD,
        "monitoring.googleapis.com/AlertPolicy",
        f"//monitoring.googleapis.com/projects/{PROD}/alertPolicies/42",
    )
    add(PROD, C + "InstanceTemplate", compute(PROD, "global", "instanceTemplates", "web-tpl"))
    add(
        PROD,
        "storage.googleapis.com/Bucket",
        "//storage.googleapis.com/shop-dm",
        {"name": "shop-dm"},
        location="us",
        labels={"goog-dm": "landing"},
    )
    add(PROD, C + "Snapshot", compute(PROD, "global", "snapshots", "web-daily"))
    add(
        PROD, "example.googleapis.com/Thing", f"//example.googleapis.com/projects/{PROD}/things/odd"
    )

    # the development project uses the same VPC
    dev = {"service": "shop", "env": "dev"}
    add(DEV, C + "Instance", compute(DEV, "zones/us-central1-b", "instances", "dev-vm"), {
        "name": "dev-vm", "status": "TERMINATED", "labels": dev,
        "networkInterfaces": [{"network": link(VPC), "subnetwork": link(DEV_NET)}],
    }, location="us-central1-b", state="TERMINATED", labels=dev)  # fmt: skip
    add(
        DEV,
        "storage.googleapis.com/Bucket",
        "//storage.googleapis.com/shop-dev-assets",
        {"name": "shop-dev-assets"},
        location="us-central1",
        labels=dev,
    )

    g.denied.add(LOCKED)
