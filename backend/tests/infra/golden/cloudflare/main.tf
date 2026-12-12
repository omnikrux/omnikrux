# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "cloudflare_zone" "zone" {
  provider = cloudflare.global_acc12345
  name     = "shop.example.com"
  account  = { "id" = var.scope_acc12345_6789 }
}

resource "cloudflare_dns_record" "zone__www_A_0" {
  provider = cloudflare.global_acc12345
  zone_id  = cloudflare_zone.zone.id
  name     = "www.shop.example.com"
  type     = "A"
  content  = "203.0.113.7"
  ttl      = 3600
}

resource "cloudflare_dns_record" "zone____MX_0" {
  provider = cloudflare.global_acc12345
  zone_id  = cloudflare_zone.zone.id
  name     = "shop.example.com"
  type     = "MX"
  content  = "mail.example.com."
  ttl      = 3600
  priority = 10
}

resource "cloudflare_certificate_pack" "cert" {
  provider              = cloudflare.global_acc12345
  zone_id               = cloudflare_zone.zone.id
  type                  = "advanced"
  certificate_authority = "lets_encrypt"
  validation_method     = "txt"
  validity_days         = 90
  hosts                 = ["shop.example.com"]
}
