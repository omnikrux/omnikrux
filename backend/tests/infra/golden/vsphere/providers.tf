# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    vsphere = { "source" = "hashicorp/vsphere", "version" = "2.18.0" }
  }
}

provider "vsphere" {
  alias = "Lab_acc12345"
}
