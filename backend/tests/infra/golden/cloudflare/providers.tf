# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    cloudflare = { "source" = "cloudflare/cloudflare", "version" = "5.29.0" }
  }
}

provider "cloudflare" {
  alias = "global_acc12345"
}
