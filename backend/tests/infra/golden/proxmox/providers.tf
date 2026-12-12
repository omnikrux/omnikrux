# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    proxmox = { "source" = "bpg/proxmox", "version" = "0.124.0" }
  }
}

provider "proxmox" {
  alias = "pve1_acc12345"
}
