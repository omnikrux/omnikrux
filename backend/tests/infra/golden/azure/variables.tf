# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

variable "db__password" {
  description = "password:db"
  type        = string
  sensitive   = true
}

variable "scope_acc12345_6789" {
  description = "scope:acc12345-6789"
  type        = string
}

variable "web__password" {
  description = "password:web"
  type        = string
  sensitive   = true
}
