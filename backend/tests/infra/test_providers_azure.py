import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers import azure
from omnikrux.infra.providers.base import Stored
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

ARM = "https://management.azure.com"
SUBS = f"{ARM}/subscriptions?api-version=2022-12-01"
GRAPH = f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
CREDS = {"kind": "bearer", "token": "tok", "tenant_id": "t", "subscription_id": "s1"}
VM = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/web"


def subs(*items):
    return {
        "value": [{"subscriptionId": i, "displayName": f"Sub {i}", "state": st} for i, st in items]
    }


def access(sub):
    base = f"{ARM}/subscriptions/{sub}/providers/Microsoft."
    return {
        f"{base}Authorization/permissions?api-version=2022-04-01": {"value": [{"actions": ["*"]}]},
        f"{base}Resources/deploymentStacks?api-version=2024-03-01": {"value": []},
        f"{base}Authorization/roleDefinitions?api-version=2022-04-01": {"value": []},
        f"{base}Authorization/roleAssignments?api-version=2022-04-01": {"value": []},
    }


async def test_resource_graph_maps_kinds_states_facts_and_pages():
    first = {"data": [
        {"id": VM, "name": "web", "type": "Microsoft.Compute/virtualMachines", "location": "westeurope",
         "subscriptionId": "s1", "tags": {"env": "prod"}, "properties": {
             "extended": {"instanceView": {"powerState": {"code": "PowerState/deallocated"}}},
             "provisioningState": "Succeeded", "timeCreated": "2026-01-01T00:00:00Z",
             "storageProfile": {"osDisk": {"osType": "Linux"},
                                "imageReference": {"offer": "ubuntu-24_04-lts", "sku": "server"}}}},
        {"id": VM + "-d1", "name": "d1", "type": "Microsoft.Compute/disks", "subscriptionId": "s1",
         "managedBy": VM.upper(), "properties": {"provisioningState": "Succeeded"}}], "$skipToken": "next"}  # fmt: skip
    second = {"data": [
        {"id": "/s/st", "name": "st", "type": "Microsoft.Storage/storageAccounts", "subscriptionId": "s1",
         "properties": {"allowBlobPublicAccess": True}},
        {"id": "/s/c", "name": "c", "type": "Microsoft.Web/certificates", "subscriptionId": "s1",
         "properties": {"expirationDate": "2027-01-01T00:00:00Z"}},
        {"id": "/s/x", "name": "x", "type": "Microsoft.Foo/bars", "subscriptionId": "s1"}]}  # fmt: skip
    http = FakeHttp(
        access("s1") | {SUBS: subs(("s1", "Enabled")), GRAPH: [first, second, {"data": []}]}
    )
    got = await azure.collect(make_ctx(CREDS, http))
    by = {r.name: r for r in got.resources}
    assert (
        by["web"].kind == "vm"
        and by["web"].state == "deallocated"
        and by["web"].facts == {"disks": 1, "os": "linux", "os_detail": "ubuntu-24_04-lts server"}
    )
    assert by["web"].tags == {"env": "prod"} and by["web"].created_at.year == 2026
    assert by["d1"].kind == "disk" and by["d1"].state == "succeeded"
    assert by["st"].facts == {"public": True} and by["c"].facts == {
        "expires": "2027-01-01T00:00:00Z"
    }
    assert by["x"].kind is None and got.scopes == 1
    graph_calls = [c for c in http.calls if c[1] == GRAPH]
    assert graph_calls[1][3]["options"]["$skipToken"] == "next"
    assert graph_calls[0][2]["Authorization"] == "Bearer tok"


async def test_disabled_subscription_is_a_problem_and_graph_403_raises():
    http = FakeHttp(
        access("s1") | {SUBS: subs(("s1", "Enabled"), ("s2", "Disabled")), GRAPH: {"data": []}}
    )
    got = await azure.collect(make_ctx(CREDS, http))
    assert got.problems == ["Subscription Sub s2: it is Disabled."] and got.scopes == 2
    assert got.unread_scopes == {"s2"}  # its stored rows are kept
    assert {tuple(c[3]["subscriptions"]) for c in http.calls if c[1] == GRAPH} == {("s1",)}
    http = FakeHttp(
        access("s1") | {SUBS: subs(("s1", "Enabled")), GRAPH: CloudError("denied", status=403)}
    )
    with pytest.raises(CloudError):
        await azure.collect(make_ctx(CREDS, http))


async def test_nsg_detail_has_firewall_rules():
    nsg = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.Network/networkSecurityGroups/n"
    raw = {"properties": {"securityRules": [
        {"properties": {"priority": 200, "direction": "Outbound", "access": "Deny", "protocol": "*",
                        "destinationAddressPrefix": "10.0.0.0/8", "destinationPortRange": "*"}},
        {"properties": {"priority": 100, "direction": "Inbound", "access": "Allow", "protocol": "Tcp",
                        "sourceAddressPrefix": "0.0.0.0/0", "destinationPortRange": "443"}}]}}  # fmt: skip
    http = FakeHttp({f"{ARM}{nsg}?api-version=2023-09-01": raw})
    got = await azure.detail(make_ctx(CREDS, http), Stored(nsg, "n", "Microsoft.Network/networkSecurityGroups", "firewall", "s1", "x"))  # fmt: skip
    assert got.sections[0]["rows"] == [
        ["In", "Allow TCP 443 from 0.0.0.0/0"],
        ["Out", "Deny all to 10.0.0.0/8"],
    ]


async def test_vm_detail_counts_disks_and_unknown_type_is_not_rich():
    raw = {"properties": {"hardwareProfile": {"vmSize": "B2s"}, "storageProfile": {
        "osDisk": {"name": "os"}, "dataDisks": [{"name": "d1"}]},
        "instanceView": {"statuses": [{"code": "PowerState/running"}]}}}  # fmt: skip
    http = FakeHttp({f"{ARM}{VM}?api-version=2024-07-01&$expand=instanceView": raw})
    got = await azure.detail(make_ctx(CREDS, http), Stored(VM, "web", "Microsoft.Compute/virtualMachines", "vm", "s1", "x"))  # fmt: skip
    assert (
        got.facts == {"disks": 2}
        and ("Size", "B2s") in got.fields
        and got.fields[0] == ("Power state", "running")
    )
    assert (await azure.detail(make_ctx(CREDS, http), Stored("/x", "x", "Microsoft.Foo/bars", None, "s1", None))).rich is False  # fmt: skip


async def test_an_off_origin_next_link_is_never_followed():
    page = subs(("s1", "Enabled")) | {"nextLink": "https://management.azure.com.evil.test/x"}
    http = FakeHttp(access("s1") | {SUBS: page, GRAPH: {"data": []}})
    await azure.collect(make_ctx(CREDS, http))
    assert not [c for c in http.calls if "evil" in c[1]]


async def test_storage_account_detail_shows_blob_versioning():
    sid = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/st"
    stored = Stored(sid, "st", "Microsoft.Storage/storageAccounts", "bucket", "s1", "x")
    base = {f"{ARM}{sid}?api-version=2023-01-01": {"properties": {}}}
    blob = f"{ARM}{sid}/blobServices/default?api-version=2023-01-01"
    http = FakeHttp(base | {blob: {"properties": {"isVersioningEnabled": True}}})
    got = await azure.detail(make_ctx(CREDS, http), stored)
    assert ("Versioning", "on") in got.fields
    http = FakeHttp(base | {blob: CloudError("denied", status=403)})
    got = await azure.detail(make_ctx(CREDS, http), stored)
    assert "Versioning" not in dict(got.fields)
