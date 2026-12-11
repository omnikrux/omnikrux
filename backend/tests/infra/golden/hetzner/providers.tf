# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    hcloud = { "source" = "hetznercloud/hcloud", "version" = "1.70.2" }
  }
}

provider "hcloud" {
  alias = "fsn1_acc12345"
}
