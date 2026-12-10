# __generated__ by OpenTofu
# A recorded azurerm `plan -generate-config-out` for a small fake Azure estate. There is no local
# Azure emulator that can import and read back (see L20 notes), so this stands in for one: it is
# what hashicorp/azurerm 5.14.0 would write for these imports, used to prove the codify shaping.

# __generated__ by OpenTofu
resource "azurerm_virtual_network" "acme_main" {
  address_space       = ["10.0.0.0/16"]
  dns_servers         = []
  location            = "eastus"
  name                = "acme-main"
  resource_group_name = "acme-prod"
  tags                = {}
}

# __generated__ by OpenTofu
resource "azurerm_managed_disk" "acme_data" {
  create_option        = "Empty"
  disk_size_gb         = 128
  location             = "eastus"
  name                 = "acme-data"
  resource_group_name  = "acme-prod"
  storage_account_type = "Premium_LRS"
  tags                 = {}
  zone                 = null
}

# __generated__ by OpenTofu
resource "azurerm_postgresql_flexible_server" "acme_orders" {
  administrator_login    = "pgadmin"
  administrator_password = null # sensitive
  location               = "eastus"
  name                   = "acme-orders"
  resource_group_name    = "acme-prod"
  sku_name               = "GP_Standard_D2s_v3"
  storage_mb             = 32768
  version                = "16"
  zone                   = null
}

# __generated__ by OpenTofu
resource "azurerm_storage_account" "acmeprodstore" {
  account_replication_type = "LRS"
  account_tier             = "Standard"
  location                 = "eastus"
  name                     = "acmeprodstore"
  resource_group_name      = "acme-prod"
  tags = {
    connection_string = "DefaultEndpointsProtocol=https;AccountName=acmeprodstore;AccountKey=acme-db-password-do-not-show;EndpointSuffix=core.windows.net"
  }
}
