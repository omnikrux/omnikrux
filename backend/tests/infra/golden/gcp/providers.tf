# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    google = { "source" = "hashicorp/google", "version" = "8.12.0" }
  }
}

provider "google" {
  alias   = "europe_west3_acc12345"
  project = var.scope_acc12345_6789
  region  = "europe-west3"
}
