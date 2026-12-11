# Hand-made recording, not read from a real cloud: what `tofu plan -generate-config-out` writes
# for these resources with digitalocean/digitalocean 2.109.0, shaped after the provider's
# documented resource arguments. It proves how OmniKrux shapes the code, never what DigitalOcean
# answers.

# __generated__ by OpenTofu
resource "digitalocean_droplet" "web_1" {
  backups           = false
  droplet_agent     = null
  graceful_shutdown = false
  image             = "ubuntu-24-04-x64"
  ipv6              = false
  monitoring        = false
  name              = "web-1"
  region            = "fra1"
  resize_disk       = true
  size              = "s-1vcpu-1gb"
  ssh_keys          = null
  tags              = ["environment:prod", "service:shop"]
  user_data         = "token=hunter2-do-secret"
  vpc_uuid          = "aaaa1111-0000-4000-8000-000000000001"
}

# __generated__ by OpenTofu
resource "digitalocean_volume" "web_data" {
  description              = null
  initial_filesystem_type  = null
  name                     = "web-data"
  region                   = "fra1"
  size                     = 20
  tags                     = []
}

# __generated__ by OpenTofu
resource "digitalocean_volume" "leftover" {
  description             = null
  initial_filesystem_type = null
  name                    = "leftover"
  region                  = "fra1"
  size                    = 50
  tags                    = []
}

# __generated__ by OpenTofu
resource "digitalocean_vpc" "shop_net" {
  description = null
  ip_range    = "10.10.0.0/20"
  name        = "shop-net"
  region      = "fra1"
}

# __generated__ by OpenTofu
resource "digitalocean_firewall" "web_fw" {
  droplet_ids = [11]
  name        = "web-fw"
  tags        = []

  inbound_rule {
    port_range       = "22"
    protocol         = "tcp"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }
  inbound_rule {
    port_range       = "443"
    protocol         = "tcp"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }
  outbound_rule {
    destination_addresses = ["0.0.0.0/0", "::/0"]
    port_range            = "53"
    protocol              = "udp"
  }
}

# __generated__ by OpenTofu
resource "digitalocean_database_cluster" "shop_db" {
  engine               = "pg"
  name                 = "shop-db"
  node_count           = 1
  private_network_uuid = "aaaa1111-0000-4000-8000-000000000001"
  region               = "fra1"
  size                 = "db-s-1vcpu-1gb"
  storage_size_mib     = "10240"
  tags                 = []
  version              = "16"
}

# __generated__ by OpenTofu
resource "digitalocean_domain" "shop_example" {
  ip_address = null
  name       = "shop.example"
}

# __generated__ by OpenTofu
resource "digitalocean_record" "a_www" {
  domain   = "shop.example"
  name     = "www"
  priority = 0
  ttl      = 3600
  type     = "A"
  value    = "203.0.113.7"
}

# __generated__ by OpenTofu
resource "digitalocean_loadbalancer" "shop_lb" {
  droplet_ids = [11]
  name        = "shop-lb"
  region      = "fra1"
  size_unit   = 1
  vpc_uuid    = "aaaa1111-0000-4000-8000-000000000001"

  forwarding_rule {
    certificate_name = "shop-cert"
    entry_port       = 443
    entry_protocol   = "https"
    target_port      = 8080
    target_protocol  = "http"
    tls_passthrough  = false
  }
}

# __generated__ by OpenTofu
resource "digitalocean_certificate" "shop_cert" {
  domains = ["shop.example"]
  name    = "shop-cert"
  type    = "lets_encrypt"
}

# __generated__ by OpenTofu
resource "digitalocean_kubernetes_cluster" "shop_k8s" {
  name     = "shop-k8s"
  region   = "fra1"
  tags     = []
  version  = "1.31.1-do.0"
  vpc_uuid = "aaaa1111-0000-4000-8000-000000000001"

  node_pool {
    name       = "pool"
    node_count = 1
    size       = "s-2vcpu-4gb"
  }
}

# __generated__ by OpenTofu
resource "digitalocean_ssh_key" "deploy" {
  name       = "deploy"
  public_key = "ssh-ed25519 AAAA"
}

# __generated__ by OpenTofu
resource "digitalocean_reserved_ip" "ip_203_0_113_50" {
  droplet_id = null
  region     = "fra1"
}
