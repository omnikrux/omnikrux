# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "azurerm_resource_group" "_shared_westeurope_acc12345" {
  provider = azurerm.westeurope_acc12345
  name     = "shop-staging-westeurope"
  location = "westeurope"
}

resource "azurerm_virtual_network" "net" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-net"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  address_space       = ["10.0.0.0/16"]
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "azurerm_subnet" "net__front" {
  provider             = azurerm.westeurope_acc12345
  name                 = "front"
  resource_group_name  = azurerm_resource_group._shared_westeurope_acc12345.name
  virtual_network_name = azurerm_virtual_network.net.name
  address_prefixes     = ["10.0.1.0/24"]
}

resource "azurerm_subnet" "net__back" {
  provider             = azurerm.westeurope_acc12345
  name                 = "back"
  resource_group_name  = azurerm_resource_group._shared_westeurope_acc12345.name
  virtual_network_name = azurerm_virtual_network.net.name
  address_prefixes     = ["10.0.2.0/24"]
}

resource "azurerm_network_security_group" "web_fw" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-web-fw"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  security_rule {
    name                       = "rule-1"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }

  security_rule {
    name                       = "rule-2"
    priority                   = 110
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "8000-8100"
    source_address_prefix      = "10.0.0.0/16"
    destination_address_prefix = "*"
  }

  security_rule {
    name                       = "rule-3"
    priority                   = 120
    direction                  = "Outbound"
    access                     = "Allow"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    destination_address_prefix = "*"
    source_address_prefix      = "*"
  }
}

resource "azurerm_public_ip" "web__ip" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-web-ip"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "azurerm_network_interface" "web" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-web-nic"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  ip_configuration {
    name                          = "internal"
    private_ip_address_allocation = "Dynamic"
    subnet_id                     = azurerm_subnet.net__front.id
    public_ip_address_id          = azurerm_public_ip.web__ip.id
  }
}

resource "azurerm_network_interface_security_group_association" "web__web_fw" {
  provider                  = azurerm.westeurope_acc12345
  network_interface_id      = azurerm_network_interface.web.id
  network_security_group_id = azurerm_network_security_group.web_fw.id
}

resource "azurerm_linux_virtual_machine" "web" {
  provider                        = azurerm.westeurope_acc12345
  name                            = "shop-staging-web"
  resource_group_name             = azurerm_resource_group._shared_westeurope_acc12345.name
  location                        = "westeurope"
  size                            = "Standard_B2s"
  network_interface_ids           = [azurerm_network_interface.web.id]
  admin_username                  = "omnikrux"
  admin_password                  = var.web__password
  disable_password_authentication = false
  tags                            = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = 30
  }
}

resource "azurerm_managed_disk" "data" {
  provider             = azurerm.westeurope_acc12345
  name                 = "shop-staging-data"
  resource_group_name  = azurerm_resource_group._shared_westeurope_acc12345.name
  location             = "westeurope"
  storage_account_type = "Premium_LRS"
  disk_size_gb         = 100
  create_option        = "Empty"
  tags                 = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "azurerm_virtual_machine_data_disk_attachment" "data" {
  provider           = azurerm.westeurope_acc12345
  managed_disk_id    = azurerm_managed_disk.data.id
  virtual_machine_id = azurerm_linux_virtual_machine.web.id
  lun                = 0
  caching            = "ReadWrite"
}

resource "azurerm_postgresql_flexible_server" "db" {
  provider                      = azurerm.westeurope_acc12345
  name                          = "shop-staging-db"
  resource_group_name           = azurerm_resource_group._shared_westeurope_acc12345.name
  location                      = "westeurope"
  version                       = "16"
  sku_name                      = "B_Standard_B1ms"
  storage_mb                    = 65536
  public_network_access_enabled = false
  backup_retention_days         = 7
  administrator_login           = "omnikrux"
  administrator_password        = var.db__password
  tags                          = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  delegated_subnet_id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.Network/virtualNetworks/n/subnets/db"
  private_dns_zone_id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.Network/privateDnsZones/z.postgres.database.azure.com"
}

resource "azurerm_storage_account" "files" {
  provider                        = azurerm.westeurope_acc12345
  name                            = "shopstagingfiles"
  resource_group_name             = azurerm_resource_group._shared_westeurope_acc12345.name
  location                        = "westeurope"
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  allow_nested_items_to_be_public = false
  tags                            = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  blob_properties {
    versioning_enabled = true
  }
}

resource "azurerm_storage_container" "files" {
  provider              = azurerm.westeurope_acc12345
  name                  = "data"
  storage_account_id    = azurerm_storage_account.files.id
  container_access_type = "private"
}

resource "azurerm_key_vault_certificate" "cert" {
  provider     = azurerm.westeurope_acc12345
  name         = "shop-staging-cert"
  key_vault_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.KeyVault/vaults/v"
  tags         = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  certificate_policy {
    issuer_parameters {
      name = "Self"
    }

    key_properties {
      exportable = true
      key_type   = "RSA"
      key_size   = 2048
      reuse_key  = false
    }

    secret_properties {
      content_type = "application/x-pkcs12"
    }

    x509_certificate_properties {
      subject            = "CN=shop.example.com"
      key_usage          = ["digitalSignature", "keyEncipherment"]
      validity_in_months = 12

      subject_alternative_names {
        dns_names = ["shop.example.com"]
      }
    }
  }
}

resource "azurerm_public_ip" "front__ip" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-front-ip"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "azurerm_lb" "front" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-front"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  sku                 = "Standard"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  frontend_ip_configuration {
    name                 = "front"
    public_ip_address_id = azurerm_public_ip.front__ip.id
  }
}

resource "azurerm_lb_backend_address_pool" "front" {
  provider        = azurerm.westeurope_acc12345
  name            = "targets"
  loadbalancer_id = azurerm_lb.front.id
}

resource "azurerm_lb_probe" "front__80" {
  provider        = azurerm.westeurope_acc12345
  name            = "port-80"
  loadbalancer_id = azurerm_lb.front.id
  port            = 80
  protocol        = "Tcp"
}

resource "azurerm_lb_rule" "front__80" {
  provider                       = azurerm.westeurope_acc12345
  name                           = "port-80"
  loadbalancer_id                = azurerm_lb.front.id
  protocol                       = "Tcp"
  frontend_port                  = 80
  backend_port                   = 80
  frontend_ip_configuration_name = "front"
  backend_address_pool_ids       = [azurerm_lb_backend_address_pool.front.id]
  probe_id                       = azurerm_lb_probe.front__80.id
}

resource "azurerm_lb_probe" "front__443" {
  provider        = azurerm.westeurope_acc12345
  name            = "port-443"
  loadbalancer_id = azurerm_lb.front.id
  port            = 443
  protocol        = "Tcp"
}

resource "azurerm_lb_rule" "front__443" {
  provider                       = azurerm.westeurope_acc12345
  name                           = "port-443"
  loadbalancer_id                = azurerm_lb.front.id
  protocol                       = "Tcp"
  frontend_port                  = 443
  backend_port                   = 443
  frontend_ip_configuration_name = "front"
  backend_address_pool_ids       = [azurerm_lb_backend_address_pool.front.id]
  probe_id                       = azurerm_lb_probe.front__443.id
}

resource "azurerm_network_interface_backend_address_pool_association" "front__web" {
  provider                = azurerm.westeurope_acc12345
  network_interface_id    = azurerm_network_interface.web.id
  ip_configuration_name   = "internal"
  backend_address_pool_id = azurerm_lb_backend_address_pool.front.id
}

resource "azurerm_dns_zone" "zone" {
  provider            = azurerm.westeurope_acc12345
  name                = "example.com"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "azurerm_dns_a_record" "zone__shop" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop"
  zone_name           = azurerm_dns_zone.zone.name
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  ttl                 = 300
  records             = ["192.0.2.10"]
}

resource "azurerm_kubernetes_cluster" "cluster" {
  provider            = azurerm.westeurope_acc12345
  name                = "shop-staging-cluster"
  resource_group_name = azurerm_resource_group._shared_westeurope_acc12345.name
  location            = "westeurope"
  kubernetes_version  = "1.33"
  dns_prefix          = "shop-staging-cluster"
  tags                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  default_node_pool {
    name                        = "main"
    vm_size                     = "Standard_D2s_v5"
    auto_scaling_enabled        = true
    min_count                   = 1
    max_count                   = 3
    node_count                  = 1
    vnet_subnet_id              = azurerm_subnet.net__front.id
    temporary_name_for_rotation = "tmp"
  }

  identity {
    type = "SystemAssigned"
  }

  node_provisioning_profile {
    mode = "Manual"
  }
}
