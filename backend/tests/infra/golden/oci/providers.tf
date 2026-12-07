# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    oci = { "source" = "oracle/oci", "version" = "9.14.0" }
  }
}

provider "oci" {
  alias  = "eu_frankfurt_1_acc12345"
  region = "eu-frankfurt-1"
}
