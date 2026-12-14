"""The Azure scan end to end: the real reader, the served app and the fake cloud's Resource
Graph. What the screens ask for is asked here."""

import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from omnikrux.infra.providers import azure
from tests.infra.conftest import served

SUB = "11111111-1111-1111-1111-111111111111"
DEV = "22222222-2222-2222-2222-222222222222"
TENANT = "33333333-3333-3333-3333-333333333333"
SECRET = "S3cretSeeded9871"


def rid(group: str, type_: str, name: str) -> str:
    return f"/subscriptions/{SUB}/resourceGroups/{group}/providers/{type_}/{name}"


VM = rid("shop", "microsoft.compute/virtualmachines", "web")
OS_DISK = rid("shop", "microsoft.compute/disks", "web-os")
DATA_DISK = rid("shop", "microsoft.compute/disks", "web-data")
NIC = rid("shop", "microsoft.network/networkinterfaces", "web-nic")
PIP = rid("shop", "microsoft.network/publicipaddresses", "web-ip")
NSG = rid("shop", "microsoft.network/networksecuritygroups", "web-nsg")
AKS = rid("shop", "microsoft.containerservice/managedclusters", "aks")
NODES = "MC_shop_aks_westeurope"


def estate(cloud) -> None:
    az = cloud.azure
    az.subscriptions[SUB] = {"tenant": TENANT, "name": "Production"}
    az.login("t", TENANT)

    def add(type_, name, group="shop", **more):
        return az.add_resource(SUB, f"microsoft.{type_}", name, group=group, **more)

    add(
        "compute/virtualmachines",
        "web",
        zones=["1"],
        tags={"service": "shop", "env": "prod", "owner": "ana"},
        properties={
            "hardwareProfile": {"vmSize": "Standard_B2s"},
            "extended": {"instanceView": {"powerState": {"code": "PowerState/running"}}},
            "osProfile": {"customData": SECRET},
            "userData": SECRET,
            "storageProfile": {
                "osDisk": {"managedDisk": {"id": OS_DISK}},
                "dataDisks": [{"managedDisk": {"id": DATA_DISK}}],
            },
            "networkProfile": {"networkInterfaces": [{"id": NIC}]},
        },
    )
    add("compute/disks", "web-os", managedBy=VM, properties={"diskState": "Attached"})
    add("compute/disks", "web-data", managedBy=VM, properties={"diskState": "Attached"})
    add("compute/disks", "old", properties={"diskState": "Unattached", "diskSizeGB": 64})
    add(
        "network/networkinterfaces",
        "web-nic",
        properties={
            "networkSecurityGroup": {"id": NSG},
            "ipConfigurations": [
                {"properties": {"privateIPAddress": "10.0.0.4", "publicIPAddress": {"id": PIP}}}
            ],
        },
    )
    add("network/publicipaddresses", "web-ip", properties={"ipAddress": "20.1.2.3"})
    add(
        "network/networksecuritygroups",
        "web-nsg",
        properties={
            "securityRules": [
                {
                    "name": "rdp",
                    "properties": {
                        "priority": 100,
                        "direction": "Inbound",
                        "access": "Allow",
                        "protocol": "Tcp",
                        "sourceAddressPrefix": "Internet",
                        "destinationPortRange": "3389",
                    },
                }
            ]
        },
    )
    add("network/virtualnetworks", "vnet")
    add("storage/storageaccounts", "files", properties={"allowBlobPublicAccess": False})
    add("sql/servers", "sql", properties={"publicNetworkAccess": "Disabled"})
    for name in ("orders", "master"):
        az.add_resource(SUB, "microsoft.sql/servers/databases", name, group="shop", parent="sql")
    add("dbforpostgresql/flexibleservers", "pg", properties={"version": "16", "state": "Ready"})
    add("dbformysql/flexibleservers", "my", tags={"managed-by": "Terraform"})
    add("documentdb/databaseaccounts", "cosmos")
    add("network/loadbalancers", "lb")
    add("network/applicationgateways", "agw")
    add(
        "containerservice/managedclusters",
        "aks",
        properties={
            "kubernetesVersion": "1.31.2",
            "provisioningState": "Succeeded",
            "agentPoolProfiles": [{"name": "system", "vmSize": "Standard_D4s_v5", "count": 3}],
        },
    )
    add("compute/virtualmachinescalesets", "aks-system-vmss", group=NODES)
    add("managedidentity/userassignedidentities", "aks-agentpool", group=NODES)
    az.resource_groups[SUB] = [{"name": NODES.lower(), "managedBy": AKS}]
    vault = add("keyvault/vaults", "vault")
    az.stacks[SUB] = [{"name": "landing", "properties": {"resources": [{"id": vault}]}}]
    # shapes nobody expects: the rows stay plain and the scan goes on
    add("network/networksecuritygroups", "odd", properties={"securityRules": ["x"]})
    add("containerservice/managedclusters", "odder", properties={"agentPoolProfiles": [{}]})
    add("web/certificates", "tls", properties={"expirationDate": "2026-12-20T00:00:00Z"})
    add("web/serverfarms", "plan")
    add(
        "web/sites",
        "api",
        properties={
            "siteConfig": {
                "appSettings": [{"name": "DB", "value": SECRET}],
                "connectionStrings": [{"name": "main", "connectionString": SECRET}],
            },
            "note": f"Endpoint=sb://x;SharedAccessKey={SECRET}",
            "outbound": f"https://x.blob.core.windows.net/c?sv=1&sig={SECRET}",
        },
    )
    add(
        "app/containerapps",
        "worker",
        properties={"template": {"containers": [{"env": [{"name": "KEY", "value": SECRET}]}]}},
    )
    az.add_resource(
        SUB,
        "microsoft.compute/virtualmachines/extensions",
        "script",
        group="shop",
        parent="web",
        properties={"settings": {"commandToExecute": f"echo {SECRET}"}},
    )
    add("containerregistry/registries", "registry")
    add("servicebus/namespaces", "bus", properties={"primaryKey": SECRET})
    add("eventhub/namespaces", "hub")
    add("network/dnszones", "example.test")
    add("operationalinsights/workspaces", "logs")
    add("insights/components", "insights")
    add("network/networkwatchers", "NetworkWatcher_westeurope", group="NetworkWatcherRG")
    add("foo/bars", "mystery")


@asynccontextmanager
async def azure_app(tmp_path, cloud):
    endpoints = json.dumps({"azure_arm": cloud.url})
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def one(it, native_id):
    return await get(it, f"resources/{rules.resource_id('az1', native_id)}")


async def test_the_whole_subscription_is_read_sorted_and_owned(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with azure_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        types = {t["type"]: t for c in inventory["categories"] for t in c["types"]}
        assert len(types) >= 25
        assert inventory["totals"]["resources"] == len(fake_cloud.azure.resources[SUB]) + 1
        named = {c["name"]: [t["type"] for t in c["types"]] for c in inventory["categories"]}
        assert named["Other"] == ["microsoft.foo/bars"]
        assert "microsoft.containerservice/managedclusters/agentpools" in named["Containers"]
        assert types["microsoft.compute/disks"]["count"] == 3

        async def owned(native_id):
            return (await one(it, native_id))["resource"]["ownership"]

        scale = rid(NODES, "microsoft.compute/virtualmachinescalesets", "aks-system-vmss")
        made = await owned(scale)
        assert made["status"] == "cloud_made" and made["parent_id"] == rules.resource_id("az1", AKS)
        os_disk = await owned(OS_DISK)
        assert os_disk["status"] == "cloud_made" and os_disk["parent_id"] == rules.resource_id(
            "az1", VM
        )
        data = await owned(DATA_DISK)
        assert data["status"] == "codable" and data["parent_id"] == rules.resource_id("az1", VM)
        my = await owned(rid("shop", "microsoft.dbformysql/flexibleservers", "my"))
        assert my["status"] == "elsewhere" and "Terraform" in my["reason"]
        vault = await owned(rid("shop", "microsoft.keyvault/vaults", "vault"))
        assert vault["status"] == "elsewhere" and "landing" in vault["reason"]

        disks = await get(it, "inventory/microsoft.compute/disks")
        assert disks["columns"][-1] == {"key": "resource_group", "label": "Resource group"}
        old = next(r for r in disks["rows"] if r["name"] == "old")
        assert [look["code"] for look in old["looks"]] == ["unattached_disks", "no_owner"]
        vm = (await get(it, "inventory/microsoft.compute/virtualmachines"))["rows"][0]
        assert vm["cells"]["public_ip"] == "20.1.2.3" and vm["cells"]["instance_type"]
        assert vm["cells"]["security_groups"] == "web-nsg"
        pools = await get(it, "inventory/microsoft.containerservice/managedclusters/agentpools")
        assert pools["rows"][0]["cells"]["instance_types"] == "Standard_D4s_v5"
        generic = await get(it, "inventory/microsoft.foo/bars")
        assert generic["rows"][0]["cells"]["resource_group"] == "shop"

        first = (await get(it, "overview"))["needs_look"][0]
        assert first["code"] == "open_admin_ports" and first["worst"] == "web-nsg"
        found = await get(it, f"search?q=group:{NODES.lower()}")
        assert {r["name"] for g in found["groups"] for r in g["resources"]} == {
            "aks-system-vmss",
            "aks-agentpool",
        }

        coverage = (await get(it, "coverage"))["accounts"][0]
        graph = next(s for s in coverage["services"] if s["service"] == "resource-graph")
        assert (graph["region"], graph["status"]) == ("Production", "read")
        assert graph["count"] == len(fake_cloud.azure.resources[SUB])
        disk_rows = [s for s in coverage["services"] if s["service"] == "microsoft.compute/disks"]
        assert disk_rows[0]["count"] == 3 and coverage["next_scan_at"] and coverage["read_at"]
        it.app.state.syncer.scans.clear()  # as after a restart
        assert [s["service"] for s in (await get(it, "scan"))["steps"]] == ["resource-graph", "iam"]

        # nothing seeded as a secret is kept or answered
        asked = ["inventory", "map", "overview", "coverage", f"search?q={SECRET}"]
        asked += [f"inventory/{t}" for t in types]
        for t in types:
            rows = (await get(it, f"inventory/{t}"))["rows"]
            asked += [f"resources/{r['id']}" for r in rows]
        for path in asked:
            text = (await it.client.get(f"/api/infra/{path}")).text
            assert SECRET not in text.replace(f'"q":"{SECRET}"', ""), path
        for db in (tmp_path / "infra").rglob("*.db*"):
            assert SECRET.encode() not in db.read_bytes(), db.name


async def test_a_refused_subscription_names_the_role_and_keeps_the_rest(tmp_path, fake_cloud):
    estate(fake_cloud)
    az = fake_cloud.azure
    az.subscriptions[DEV] = {"tenant": TENANT, "name": "Development"}
    az.add_resource(DEV, "microsoft.network/virtualnetworks", "dev-net")
    async with azure_app(tmp_path, fake_cloud) as it:
        total = (await get(it, "inventory"))["totals"]["resources"]
        az.denied = {DEV}
        await it.synced(seconds=20)
        assert (await get(it, "inventory"))["totals"]["resources"] == total  # kept, not gone
        rows = (await get(it, "coverage"))["accounts"][0]["services"]
        refused = next(s for s in rows if s["region"] == "Development")
        assert (refused["status"], refused["action"]) == ("denied", "Reader")
        steps = (await get(it, "scan"))["steps"]
        assert {s["region"]: s["status"] for s in steps} == {
            "Production": "done",
            "Development": "denied",
        }
        az.denied = {SUB, DEV}  # nothing readable: the account fails and still says why
        await it.synced(seconds=20)
        rows = (await get(it, "coverage"))["accounts"][0]["services"]
        assert [(s["status"], s["action"]) for s in rows] == [("denied", "Reader")] * 2


async def test_a_role_on_part_of_a_subscription_never_drops_what_it_stops_showing(
    tmp_path, fake_cloud
):
    estate(fake_cloud)
    az = fake_cloud.azure
    async with azure_app(tmp_path, fake_cloud) as it:
        total = (await get(it, "inventory"))["totals"]["resources"]
        az.partial = {SUB}
        az.resources[SUB] = az.resources[SUB][:3]  # Resource Graph just answers with less
        await it.synced(seconds=20)
        assert (await get(it, "inventory"))["totals"]["resources"] == total
        rows = (await get(it, "coverage"))["accounts"][0]["services"]
        assert (rows[0]["status"], rows[0]["action"]) == ("denied", "Reader")


def test_the_first_rule_that_speaks_for_the_internet_decides():
    def rule(priority, access, ports, source="*", **more):
        return {
            "properties": {
                "priority": priority,
                "direction": "Inbound",
                "access": access,
                "protocol": "*",
                "sourceAddressPrefix": source,
                "destinationPortRange": ports,
                "destinationAddressPrefix": "*",
                **more,
            }
        }

    assert azure._open_ports([rule(100, "Allow", "20-25", "0.0.0.0/0")]) == [22]
    assert azure._open_ports([rule(100, "Deny", "*"), rule(200, "Allow", "22")]) == []
    assert azure._open_ports([rule(300, "Allow", "22", "10.0.0.0/8")]) == []
    partial = rule(100, "Deny", "22", destinationAddressPrefix="10.0.0.1")
    assert azure._open_ports([partial, rule(200, "Allow", "22")]) == [22]


def test_secret_shaped_properties_are_hidden_and_plain_ones_kept():
    doc = {
        "primaryKey": "a",
        "key1": "b",
        "publicKey": "ssh-rsa x",
        "keyVault": "v",
        "tags": [{"key": "env", "value": "prod"}],
        "parameters": {"p": "c"},
        "url": "https://x/?code=d&x=1",
        "link": "https://h:8443/a@b?access_token=e&api_key=f",
        "proxy": "mongodb://acct:ab/cd==@host",
        "outputs": {"result": "g"},
        "enabled": True,
    }
    assert azure._hide(doc) == {
        "primaryKey": "(hidden)",
        "key1": "(hidden)",
        "publicKey": "ssh-rsa x",
        "keyVault": "v",
        "tags": [{"key": "env", "value": "prod"}],
        "parameters": "(hidden)",
        "url": "https://x/?code=(hidden)&x=1",
        "link": "https://h:8443/a@b?access_token=(hidden)&api_key=(hidden)",
        "proxy": "mongodb://acct:(hidden)@host",
        "outputs": "(hidden)",
        "enabled": True,
    }


def test_one_day_of_backups_reads_as_one_day():
    low = "microsoft.dbforpostgresql/flexibleservers"
    props = {"backup": {"backupRetentionDays": 1}}
    _, cells, _ = azure._typed({}, low, props, {}, {})
    assert cells["backups"] == "1 day"


async def access(it) -> dict:
    return (await it.client.get("/internal/access")).json()["accounts"][0]


async def test_who_holds_a_role_is_listed_and_a_refused_read_never_passes(tmp_path, fake_cloud):
    estate(fake_cloud)
    az = fake_cloud.azure
    az.add_resource(SUB, "microsoft.web/sites", "api", identity={"principalId": "p-mi"})
    az.roles[SUB] = [
        {
            "id": f"/subscriptions/{SUB}/x/roleDefinitions/owner-role",
            "properties": {"roleName": "Owner"},
        }
    ]
    scope = f"/subscriptions/{SUB}"
    az.assignments[SUB] = [
        {"properties": {"principalId": pid, "principalType": kind, "scope": scope,
                        "roleDefinitionId": f"{scope}/x/roleDefinitions/owner-role"}}
        for pid, kind in (("p-user", "User"), ("p-group", "Group"), ("p-app", "ServicePrincipal"),
                          ("p-mi", "ServicePrincipal"))
    ]  # fmt: skip
    async with azure_app(tmp_path, fake_cloud) as it:
        shared = await access(it)
        assert shared["iam"] and not shared["error"]
        got = {p["native_id"]: (p["type"], p["name"], p["person"]) for p in shared["principals"]}
        assert got == {
            "p-user": ("entra:user", "p-user", True),
            "p-group": ("entra:group", "p-group", False),
            "p-app": ("entra:serviceprincipal", "p-app", False),
            "p-mi": ("entra:managedidentity", "api", False),
        }
        user = await one(it, "p-user")
        assert user["resource"]["ownership"]["status"] == "elsewhere"
        assert f"Owner at {scope}" in json.dumps(user)

        az.iam_denied.add(SUB)
        await it.synced(seconds=20)
        shared = await access(it)
        assert "IAM was not fully read" in shared["error"]
        assert len(shared["principals"]) == 4  # a refused read keeps what was known
