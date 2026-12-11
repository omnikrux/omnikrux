"""A seeded fake Oracle Cloud estate: a network compartment with one VCN that two others use,
production and development compartments, a region the read login may not search and a list it
may not read. Served by `tests/fakecloud.py`'s OCI routes under `/oci/x/`."""

SECRET = "0racleSeeded7731"
REGION, LOCKED = "eu-frankfurt-1", "uk-london-1"
AD = "Uocm:EU-FRANKFURT-1-AD-1"
TENANCY = "ocid1.tenancy.oc1..shop"


def ocid(kind: str, name: str) -> str:
    return f"ocid1.{kind}.oc1.{REGION}.{name}"


NET_C, PROD_C, DEV_C = (f"ocid1.compartment.oc1..{n}" for n in ("network", "shopprod", "shopdev"))
VCN = ocid("vcn", "shared")
PROD_NET, DEV_NET = ocid("subnet", "prod"), ocid("subnet", "dev")
DEFAULT_SL, WEB_SL = ocid("securitylist", "default"), ocid("securitylist", "web")
DEFAULT_RT, DEFAULT_DHCP = ocid("routetable", "default"), ocid("dhcpoptions", "default")
ZONE = ocid("dns-zone", "shop")
WEB, NODE, DEV_VM = ocid("instance", "web"), ocid("instance", "okenode"), ocid("instance", "devvm")
BOOT, DATA, OLD = ocid("bootvolume", "web"), ocid("volume", "webdata"), ocid("volume", "old")
BACKUP = ocid("volumebackup", "daily")
ADB, MYSQL = ocid("autonomousdatabase", "orders"), ocid("mysqldbsystem", "devdb")
OKE, LB = ocid("cluster", "shop"), ocid("loadbalancer", "shop")
ASSETS, LOGS, STATE = ocid("bucket", "assets"), ocid("bucket", "logs"), ocid("bucket", "tfstate")
VAULT_SECRET = ocid("vaultsecret", "db")
SHOP, DEV = {"service": "shop", "env": "prod"}, {"service": "shop", "env": "dev"}


def estate(cloud) -> None:
    o = cloud.oci

    def add(type_, ident, name, comp, doc=None, path=None, tags=None, state="AVAILABLE",
            region=REGION):  # fmt: skip
        """One search result; `doc` is its whole document, listed under `path`."""
        item = {"resourceType": type_, "identifier": ident, "displayName": name,
                "compartmentId": comp, "lifecycleState": state, "freeformTags": tags or {},
                "timeCreated": "2026-06-01T00:00:00Z"}  # fmt: skip
        o.search.setdefault(region, []).append(item)
        if path:
            whole = {"id": ident, "displayName": name, "compartmentId": comp,
                     "lifecycleState": state, "freeformTags": tags or {}, **(doc or {})}  # fmt: skip
            o.lists.setdefault((region, path), []).append(whole)

    for comp, name in ((NET_C, "network"), (PROD_C, "shop-prod"), (DEV_C, "shop-dev")):
        add("Compartment", comp, name, TENANCY, state="ACTIVE")
    add("Policy", "ocid1.policy.oc1..admins", "shop-admins", TENANCY, state="ACTIVE")

    # the network compartment: one VCN production and development both use
    add("Vcn", VCN, "shared-vcn", NET_C, {"cidrBlocks": ["10.0.0.0/16"], "dnsLabel": "shared",
        "defaultSecurityListId": DEFAULT_SL, "defaultRouteTableId": DEFAULT_RT,
        "defaultDhcpOptionsId": DEFAULT_DHCP}, "iaas/20160918/vcns")  # fmt: skip
    add("SecurityList", DEFAULT_SL, "Default Security List for shared-vcn", NET_C,
        {"vcnId": VCN, "ingressSecurityRules": [], "egressSecurityRules": []},
        "iaas/20160918/securityLists")  # fmt: skip
    add("SecurityList", WEB_SL, "web-sl", NET_C, {"vcnId": VCN, "ingressSecurityRules": [
        {"protocol": "6", "source": "0.0.0.0/0",
         "tcpOptions": {"destinationPortRange": {"min": 22, "max": 22}}}],
        "egressSecurityRules": [{"protocol": "all", "destination": "0.0.0.0/0"}]},
        "iaas/20160918/securityLists")  # fmt: skip
    add("RouteTable", DEFAULT_RT, "Default Route Table for shared-vcn", NET_C)
    add("DHCPOptions", DEFAULT_DHCP, "Default DHCP Options for shared-vcn", NET_C)
    for net, name, cidr, lists in ((PROD_NET, "prod-subnet", "10.0.1.0/24", [WEB_SL]),
                                   (DEV_NET, "dev-subnet", "10.0.2.0/24", [DEFAULT_SL])):  # fmt: skip
        add("Subnet", net, name, NET_C, {"vcnId": VCN, "cidrBlock": cidr,
            "securityListIds": lists}, "iaas/20160918/subnets")  # fmt: skip
    add("InternetGateway", ocid("internetgateway", "igw"), "igw", NET_C)
    add("CustomerDnsZone", ZONE, "shop.example.com", NET_C, {"zoneType": "PRIMARY"},
        "dns/20180115/zones", state="ACTIVE")  # fmt: skip
    o.refused.add((REGION, "dns/20180115/zones"))  # the read login may not list DNS zones

    # production
    add("Instance", WEB, "web", PROD_C, {"shape": "VM.Standard.E4.Flex", "availabilityDomain": AD,
        "metadata": {"ssh_authorized_keys": "ssh-ed25519 AAAAC3Nz shop", "user_data": SECRET},
        "extendedMetadata": {"db_password": SECRET}}, "iaas/20160918/instances", SHOP,
        "RUNNING")  # fmt: skip
    add("BootVolume", BOOT, "web (Boot Volume)", PROD_C, tags=SHOP)
    add("Volume", DATA, "web-data", PROD_C, {"sizeInGBs": 100, "vpusPerGB": 10,
        "availabilityDomain": AD}, "iaas/20160918/volumes", SHOP)  # fmt: skip
    add("Volume", OLD, "old-data", PROD_C, {"sizeInGBs": 50, "vpusPerGB": 0,
        "availabilityDomain": AD}, "iaas/20160918/volumes")  # fmt: skip
    o.lists[(REGION, "iaas/20160918/volumeAttachments")] = [
        {"id": ocid("volumeattachment", "data"), "compartmentId": PROD_C, "volumeId": DATA,
         "instanceId": WEB, "lifecycleState": "ATTACHED"}]  # fmt: skip
    o.lists[(REGION, "iaas/20160918/bootVolumeAttachments")] = [
        {"id": ocid("bootvolumeattachment", "web"), "compartmentId": PROD_C,
         "availabilityDomain": AD, "bootVolumeId": BOOT, "instanceId": WEB,
         "lifecycleState": "ATTACHED"}]  # fmt: skip
    add("VolumeBackup", BACKUP, "web-data-daily", PROD_C)
    add("AutonomousDatabase", ADB, "orders-db", PROD_C, {"dbWorkload": "OLTP",
        "dbVersion": "23ai", "computeCount": 2, "computeModel": "ECPU",
        "dataStorageSizeInTBs": 1, "subnetId": PROD_NET,
        "privateEndpoint": "orders.adb.eu-frankfurt-1.oraclecloud.com"},
        "database/20160918/autonomousDatabases", SHOP)  # fmt: skip
    add("ClustersCluster", OKE, "shop-oke", PROD_C, {"vcnId": VCN,
        "kubernetesVersion": "v1.31.1", "endpointConfig": {"subnetId": PROD_NET},
        "endpoints": {"publicEndpoint": "130.61.0.1:6443"}},
        "containerengine/20180222/clusters", SHOP, "ACTIVE")  # fmt: skip
    add("Instance", NODE, "oke-node-1", PROD_C, {"shape": "VM.Standard.E4.Flex",
        "availabilityDomain": AD, "metadata": {"oke-cluster-id": OKE}},
        "iaas/20160918/instances", state="RUNNING")  # fmt: skip
    add("LoadBalancer", LB, "shop-lb", PROD_C, {"isPrivate": False, "subnetIds": [PROD_NET],
        "ipAddresses": [{"ipAddress": "130.61.0.2"}],
        "listeners": {"https": {"protocol": "HTTP", "port": 443}}},
        "iaas/20170115/loadBalancers", SHOP, "ACTIVE")  # fmt: skip
    # a bucket gone between the search and its read: only that one is not read in full
    add("Bucket", ocid("bucket", "gone"), "gone", PROD_C, state="ACTIVE")
    for bucket, name, access, tags in ((ASSETS, "shop-assets", "ObjectRead", SHOP),
                                       (LOGS, "shop-logs", "NoPublicAccess", SHOP),
                                       (STATE, "tf-state", "NoPublicAccess",
                                        {"managed-by": "Terraform"})):  # fmt: skip
        add("Bucket", bucket, name, PROD_C, tags=tags, state="ACTIVE")
        o.buckets[(REGION, name)] = {"name": name, "compartmentId": PROD_C,
                                     "publicAccessType": access, "freeformTags": tags}  # fmt: skip
    add("VaultSecret", VAULT_SECRET, "db-password", PROD_C, state="ACTIVE")
    add("Widget", ocid("widget", "odd"), "odd", PROD_C)

    # development uses the same VCN
    add("MysqlDbSystem", MYSQL, "dev-db", DEV_C, {"mysqlVersion": "8.4.0",
        "shapeName": "MySQL.2", "subnetId": DEV_NET, "dataStorageSizeInGBs": 50,
        "availabilityDomain": AD, "backupPolicy": {"isEnabled": True, "retentionInDays": 7}},
        "mysql/20190415/dbSystems", DEV, "ACTIVE")  # fmt: skip
    add("Instance", DEV_VM, "dev-vm", DEV_C, {"shape": "VM.Standard.A1.Flex",
        "availabilityDomain": AD, "metadata": {}}, "iaas/20160918/instances", DEV,
        "STOPPED")  # fmt: skip

    o.denied.add(LOCKED)
