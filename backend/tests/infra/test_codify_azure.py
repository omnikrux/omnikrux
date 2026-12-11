"""The code writer for Azure against recorded azurerm output (`tests/infra/codify_azure/`). No
local Azure emulator can import and read back (see L20 notes), so `generated.tf` stands in for
what `plan -generate-config-out` would write; these prove the codify shaping, the provider block
and that an Azure secret never reaches the code. Real Azure stays unverified."""

import json
import re
from pathlib import Path

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen import imported as m

HERE = Path(__file__).parent / "codify_azure"
GENERATED = m.parse((HERE / "generated.tf").read_text())
SCHEMA = m.schema_of(
    json.loads((HERE / "schema.json").read_text()), {a.split(".")[0] for a in GENERATED}
)
SECRET = "acme-db-password-do-not-show"  # in the storage account's connection string


def written() -> tuple[str, list[str]]:
    """Least code, fix rules and secrets for the recording, as the pipeline runs them."""
    blocks, variables = [], []
    for address, items in GENERATED.items():
        tf, name = address.split(".")
        piece = m.Piece("r", "", tf, name, "", "eastus", generated=items)
        piece.items = m.least(tf, items, SCHEMA[tf], "eastus")
        m.fix(piece)
        for found in m.secrets(piece.items):
            variable = f"{name}__{re.sub(r'[^a-z0-9]+', '_', found.label.lower())}"
            m.to_variable(found, variable)
            variables.append(variable)
        blocks.append(piece.text())
    return "\n".join(blocks), variables


def test_the_recording_parses_and_the_password_is_empty():
    assert set(GENERATED) == {
        "azurerm_virtual_network.acme_main",
        "azurerm_managed_disk.acme_data",
        "azurerm_postgresql_flexible_server.acme_orders",
        "azurerm_storage_account.acmeprodstore",
    }
    server = {i.name: i for i in GENERATED["azurerm_postgresql_flexible_server.acme_orders"]}
    assert server["administrator_login"].value == '"pgadmin"'
    assert server["administrator_password"].empty()  # the cloud never gives it back


def test_least_code_keeps_what_a_reader_needs_and_drops_defaults():
    text, _ = written()
    vnet = text[text.index('resource "azurerm_virtual_network"') :].split("\n}\n")[0]
    for name in ("name", "resource_group_name", "location", "address_space"):
        assert re.search(rf"(?m)^  {name}\s*=", vnet), name
    assert "dns_servers" not in vnet  # empty optional left out
    assert "zone = null" not in text  # the disk and server keep no null optional
    disk = text[text.index('resource "azurerm_managed_disk"') :].split("\n}\n")[0]
    assert 'storage_account_type = "Premium_LRS"' in disk


def test_the_azure_password_is_a_guided_question_and_never_in_the_code():
    assert m.NEVER["azurerm_postgresql_flexible_server"] == "administrator_password"
    assert m.NEVER["azurerm_mysql_flexible_server"] == "administrator_password"
    assert m.NEVER["azurerm_mssql_server"] == "administrator_login_password"
    text, _ = written()
    # the never-returned password is not written as a value anywhere
    assert "administrator_password" not in text


def test_a_connection_string_secret_becomes_a_variable_not_a_literal():
    text, variables = written()
    assert SECRET not in text
    assert variables == ["acmeprodstore__tags_connection_string"]
    assert re.search(r"connection_string\s*=\s*var\.acmeprodstore__tags_connection_string", text)


def test_an_azure_import_id_keeps_its_full_path_without_a_region_suffix():
    arm = "/subscriptions/s1/resourceGroups/acme-prod/providers/Microsoft.Network/virtualNetworks/acme-main"
    piece = m.Piece("r", "microsoft.network/virtualnetworks", "azurerm_virtual_network",
                    "acme_main", arm, "eastus2")  # fmt: skip
    block = m.import_block(piece, "eastus")  # the state's region differs from the resource's
    assert f'id = "{arm}"' in block  # the ARM path is untouched: no "@eastus2" (that is aws 6.x)
    assert "@" not in block


def test_the_provider_block_is_azurerm_and_adds_local_only_with_an_override():
    plain = m.providers("azure", "eastus", None)
    assert 'provider "azurerm"' in plain and "azurerm" in plain
    assert "metadata_host" not in plain  # no override: real-Azure block, byte for byte
    assert "subscription_id" not in plain  # ARM_SUBSCRIPTION_ID carries it at plan time

    local = CloudEndpoints.from_json(
        '{"azure_login": "http://127.0.0.1:5005", "azure_arm": "http://127.0.0.1:5005"}'
    )
    faked = m.providers("azure", "eastus", local)
    assert re.search(r'metadata_host\s*=\s*"127\.0\.0\.1"', faked)
    assert re.search(r"skip_provider_registration\s*=\s*true", faked)
    # the override adds only local settings; without it the block is unchanged
    assert m.providers("azure", "eastus", CloudEndpoints()) == plain


def test_write_the_code_spells_resource_groups_as_azurerm_parses_them():
    # Resource Graph can send `resourcegroups`; azurerm 5.14.0 refuses that spelling (L32)
    arm = "/subscriptions/s1/resourcegroups/acme-prod/providers/Microsoft.Network/dnszones/acme.io"
    assert m.import_id("microsoft.network/dnszones", arm) == (
        "/subscriptions/s1/resourceGroups/acme-prod/providers/Microsoft.Network/dnsZones/acme.io"
    )
    named = (
        "/subscriptions/s1/resourcegroups/dnszones/providers/Microsoft.Network/dnszones/dnszones"
    )
    assert m.import_id("microsoft.network/dnszones", named) == (
        "/subscriptions/s1/resourceGroups/dnszones/providers/Microsoft.Network/dnsZones/dnszones"
    )
