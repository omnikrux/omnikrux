# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    azurerm = { "source" = "hashicorp/azurerm", "version" = "5.14.0" }
  }
}

provider "azurerm" {
  alias           = "westeurope_acc12345"
  subscription_id = var.scope_acc12345_6789

  features {}
}
