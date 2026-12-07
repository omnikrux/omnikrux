# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

variable "db_password" {
  description = "password:db"
  type        = string
  sensitive   = true
}
