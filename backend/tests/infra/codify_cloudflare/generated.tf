# Hand-made recording, not read from a real cloud: what `tofu plan -generate-config-out` writes
# for these resources with cloudflare/cloudflare 5.29.0, shaped after the provider's documented
# resource arguments. It proves how OmniKrux shapes the code, never what Cloudflare answers.

# __generated__ by OpenTofu
resource "cloudflare_zone" "shop_example" {
  account = {
    id = "0123456789abcdef0123456789abcdef"
  }
  name   = "shop.example"
  paused = false
  type   = "full"
}

resource "cloudflare_zone" "blog_example" {
  account = {
    id = "0123456789abcdef0123456789abcdef"
  }
  name   = "blog.example"
  paused = false
  type   = "full"
}

resource "cloudflare_dns_record" "a_www_shop_example" {
  content  = "203.0.113.7"
  name     = "www.shop.example"
  proxied  = true
  ttl      = 1
  type     = "A"
  zone_id  = "aaaa1111aaaa1111aaaa1111aaaa1111"
}

resource "cloudflare_dns_record" "mx_shop_example" {
  content  = "mail.shop.example"
  name     = "shop.example"
  proxied  = false
  priority = 10
  ttl      = 1
  type     = "MX"
  zone_id  = "aaaa1111aaaa1111aaaa1111aaaa1111"
}

resource "cloudflare_dns_record" "txt_shop_example" {
  content  = "v=spf1 -all"
  name     = "shop.example"
  proxied  = false
  ttl      = 1
  type     = "TXT"
  zone_id  = "aaaa1111aaaa1111aaaa1111aaaa1111"
}

resource "cloudflare_dns_record" "cname_www_blog_example" {
  content  = "blog.example"
  name     = "www.blog.example"
  proxied  = false
  ttl      = 1
  type     = "CNAME"
  zone_id  = "bbbb2222bbbb2222bbbb2222bbbb2222"
}

resource "cloudflare_certificate_pack" "pay_shop_example" {
  certificate_authority = "lets_encrypt"
  hosts                 = ["pay.shop.example"]
  type                  = "advanced"
  validation_method     = "txt"
  validity_days         = 90
  zone_id               = "aaaa1111aaaa1111aaaa1111aaaa1111"
}

resource "cloudflare_r2_bucket" "assets" {
  account_id    = "0123456789abcdef0123456789abcdef"
  jurisdiction  = "default"
  location      = "WEUR"
  name          = "assets"
  storage_class = "Standard"
}

resource "cloudflare_r2_bucket" "private_logs" {
  account_id   = "0123456789abcdef0123456789abcdef"
  jurisdiction = "default"
  location     = "WEUR"
  name         = "private-logs"
}
