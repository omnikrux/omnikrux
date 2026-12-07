# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

terraform {
  required_providers {
    aws = { "source" = "hashicorp/aws", "version" = "6.73.0" }
  }
}

provider "aws" {
  alias  = "eu_central_1_acc12345"
  region = "eu-central-1"
}
