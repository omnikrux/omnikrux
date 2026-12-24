"""The Azure split: resource group first, then tags, then links, then region. Pure, no I/O.
AWS keeps tags first; the per-provider difference lives in the scoring, not a second propose()."""

from omnikrux.infra import split


def az(rid, type_, group=None, service=None, env=None, region="eastus"):
    return split.Item(rid, rid, rid, type_, region, service, env, group)


def test_resource_group_is_the_first_signal_then_tags_refine_it():
    items = [
        az("vm1", "microsoft.compute/virtualmachines", group="acme-prod"),
        az("vm2", "microsoft.compute/virtualmachines", group="acme-prod", service="orders"),
        az("vm3", "microsoft.compute/virtualmachines", group="acme-dev", env="dev"),
    ]
    got = split.propose(items, {}, {})
    # no tag: the resource group names the state
    assert got["vm1"].home == ("service", "acme-prod", None, "eastus")
    assert got["vm1"].why == "Resource group acme-prod"
    # a service tag refines the group's state and the why names both
    assert got["vm2"].home == ("service", "orders", None, "eastus")
    assert got["vm2"].why == "Resource group acme-prod, tag service=orders"
    assert got["vm3"].home == ("service", "acme-dev", "dev", "eastus")


def test_a_vnet_goes_to_the_network_foundation_not_its_resource_group():
    items = [
        az("vnet", "microsoft.network/virtualnetworks", group="acme-net"),
        az("vm1", "microsoft.compute/virtualmachines", group="acme-prod", service="orders"),
        az("vm2", "microsoft.compute/virtualmachines", group="acme-prod", service="search"),
    ]
    uses = {"vm1": {"vnet"}, "vm2": {"vnet"}}
    got = split.propose(items, uses, {})
    assert got["vnet"].home == ("foundation", "network", "eastus")


def test_a_nic_and_a_disk_follow_their_one_resource_not_the_group():
    items = [
        az("vm", "microsoft.compute/virtualmachines", group="acme-prod", service="orders"),
        az("nic", "microsoft.network/networkinterfaces", group="acme-prod"),
        az("disk", "microsoft.compute/disks", group="acme-prod"),
    ]
    uses = {"vm": {"nic", "disk"}}  # the VM names its NIC and OS disk
    got = split.propose(items, uses, {})
    assert got["nic"].home == ("service", "orders", None, "eastus")
    assert got["disk"].home == ("service", "orders", None, "eastus")
    assert "Used only by orders" in got["nic"].why


def test_a_key_vault_two_services_use_goes_to_the_identity_foundation():
    items = [
        az("kv", "microsoft.keyvault/vaults", group="shared"),
        az("a", "microsoft.compute/virtualmachines", group="acme-prod", service="orders"),
        az("b", "microsoft.compute/virtualmachines", group="acme-prod", service="search"),
    ]
    uses = {"a": {"kv"}, "b": {"kv"}}
    got = split.propose(items, uses, {})
    assert got["kv"].home == ("foundation", "identity", None)
    assert "orders" in got["kv"].why and "search" in got["kv"].why


def test_a_state_never_mixes_providers_so_family_covers_both():
    # AWS and Azure type strings never collide, so one family() lookup serves both
    assert split.family("ec2:vpc") == "network"
    assert split.family("microsoft.network/virtualnetworks") == "network"
    assert split.family("microsoft.keyvault/vaults") == "identity"
    assert split.family("microsoft.network/dnszones") == "dns"
    assert split.family("microsoft.compute/virtualmachines") is None  # a service resource


def test_a_link_is_found_whatever_the_capitals():
    disk = "/subscriptions/s/resourceGroups/shop/providers/Microsoft.Compute/disks/web-os"
    items = [az("vm", "microsoft.compute/virtualmachines"), az(disk, "microsoft.compute/disks")]
    named = disk.replace("shop", "SHOP")
    assert split.links(items, {"vm": {"osDisk": {"id": named}}})["vm"] == {disk}
