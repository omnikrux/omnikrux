# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    digitalocean = { "source" = "digitalocean/digitalocean", "version" = "2.109.0" }
  }
}

provider "digitalocean" {
  alias = "fra1_acc12345"
}
