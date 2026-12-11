# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "digitalocean_vpc" "net" {
  provider = digitalocean.fra1_acc12345
  name     = "shop-staging-net"
  region   = "fra1"
  ip_range = "10.10.0.0/20"
}

resource "digitalocean_firewall" "web_fw" {
  provider    = digitalocean.fra1_acc12345
  name        = "shop-staging-web-fw"
  droplet_ids = [digitalocean_droplet.web.id]

  inbound_rule {
    protocol         = "tcp"
    port_range       = "443"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }

  inbound_rule {
    protocol         = "tcp"
    port_range       = "8000-8100"
    source_addresses = ["10.10.0.0/20"]
  }

  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0"]
  }
}

resource "digitalocean_droplet" "web" {
  provider = digitalocean.fra1_acc12345
  name     = "shop-staging-web"
  size     = "s-1vcpu-1gb"
  image    = "ubuntu-24-04-x64"
  region   = "fra1"
  vpc_uuid = digitalocean_vpc.net.id
  tags     = ["service:shop", "environment:staging", "managed-by:omnikrux"]

  lifecycle {
    ignore_changes = [ssh_keys, user_data]
  }
}

resource "digitalocean_volume" "data" {
  provider                = digitalocean.fra1_acc12345
  name                    = "shop-staging-data"
  region                  = "fra1"
  size                    = 100
  initial_filesystem_type = "ext4"
  tags                    = ["service:shop", "environment:staging", "managed-by:omnikrux"]
}

resource "digitalocean_volume_attachment" "data" {
  provider   = digitalocean.fra1_acc12345
  droplet_id = digitalocean_droplet.web.id
  volume_id  = digitalocean_volume.data.id
}

resource "digitalocean_database_cluster" "db" {
  provider             = digitalocean.fra1_acc12345
  name                 = "shop-staging-db"
  engine               = "pg"
  version              = "16"
  size                 = "db-s-1vcpu-1gb"
  region               = "fra1"
  node_count           = 1
  storage_size_mib     = "10240"
  private_network_uuid = digitalocean_vpc.net.id
  tags                 = ["service:shop", "environment:staging", "managed-by:omnikrux"]
}

resource "digitalocean_database_firewall" "db" {
  provider   = digitalocean.fra1_acc12345
  cluster_id = digitalocean_database_cluster.db.id

  rule {
    type  = "ip_addr"
    value = digitalocean_vpc.net.ip_range
  }
}

resource "digitalocean_spaces_bucket" "files" {
  provider = digitalocean.fra1_acc12345
  name     = "shop-staging-files"
  region   = "fra1"
  acl      = "private"

  versioning {
    enabled = true
  }
}

resource "digitalocean_domain" "zone" {
  provider = digitalocean.fra1_acc12345
  name     = "shop.example.com"
}

resource "digitalocean_record" "zone__www_A_0" {
  provider = digitalocean.fra1_acc12345
  domain   = digitalocean_domain.zone.id
  type     = "A"
  name     = "www"
  value    = "203.0.113.7"
  ttl      = 3600
}

resource "digitalocean_record" "zone____MX_0" {
  provider = digitalocean.fra1_acc12345
  domain   = digitalocean_domain.zone.id
  type     = "MX"
  name     = "@"
  value    = "mail.example.com."
  ttl      = 3600
  priority = 10
}

resource "digitalocean_certificate" "cert" {
  provider = digitalocean.fra1_acc12345
  name     = "shop-staging-cert"
  type     = "lets_encrypt"
  domains  = ["shop.example.com"]
}

resource "digitalocean_loadbalancer" "front" {
  provider    = digitalocean.fra1_acc12345
  name        = "shop-staging-front"
  region      = "fra1"
  size_unit   = 1
  vpc_uuid    = digitalocean_vpc.net.id
  droplet_ids = [digitalocean_droplet.web.id]

  forwarding_rule {
    entry_protocol   = "https"
    entry_port       = 443
    target_protocol  = "http"
    target_port      = 80
    certificate_name = digitalocean_certificate.cert.name
  }
}

resource "digitalocean_kubernetes_cluster" "kube" {
  provider = digitalocean.fra1_acc12345
  name     = "shop-staging-kube"
  region   = "fra1"
  version  = "1.31.1-do.0"
  vpc_uuid = digitalocean_vpc.net.id
  tags     = ["service:shop", "environment:staging", "managed-by:omnikrux"]

  node_pool {
    name       = "main"
    size       = "s-2vcpu-4gb"
    node_count = 2
  }
}

resource "digitalocean_kubernetes_node_pool" "kube__burst" {
  provider   = digitalocean.fra1_acc12345
  cluster_id = digitalocean_kubernetes_cluster.kube.id
  name       = "burst"
  size       = "s-2vcpu-4gb"
  auto_scale = true
  min_nodes  = 1
  max_nodes  = 3
}
