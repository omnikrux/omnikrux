# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "hcloud_network" "net" {
  provider = hcloud.fsn1_acc12345
  name     = "shop-staging-net"
  ip_range = "10.0.0.0/16"
  labels   = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "hcloud_network_subnet" "net__front" {
  provider     = hcloud.fsn1_acc12345
  network_id   = hcloud_network.net.id
  type         = "cloud"
  network_zone = "eu-central"
  ip_range     = "10.0.1.0/24"
}

resource "hcloud_firewall" "web_fw" {
  provider = hcloud.fsn1_acc12345
  name     = "shop-staging-web-fw"
  labels   = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "443"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "8000-8100"
    source_ips = ["10.0.0.0/16"]
  }

  rule {
    direction       = "out"
    protocol        = "icmp"
    destination_ips = ["0.0.0.0/0"]
  }
}

resource "hcloud_server" "web" {
  provider     = hcloud.fsn1_acc12345
  name         = "shop-staging-web"
  server_type  = "cx22"
  image        = "ubuntu-24.04"
  location     = "fsn1"
  labels       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  firewall_ids = [hcloud_firewall.web_fw.id]
  depends_on   = [hcloud_network_subnet.net__front]

  network {
    network_id = hcloud_network.net.id
  }

  lifecycle {
    ignore_changes = [ssh_keys, user_data]
  }
}

resource "hcloud_volume" "data" {
  provider  = hcloud.fsn1_acc12345
  name      = "shop-staging-data"
  size      = 100
  format    = "ext4"
  server_id = hcloud_server.web.id
  labels    = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "hcloud_managed_certificate" "cert" {
  provider     = hcloud.fsn1_acc12345
  name         = "shop-staging-cert"
  domain_names = ["shop.example.com"]
  labels       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "hcloud_load_balancer" "front" {
  provider           = hcloud.fsn1_acc12345
  name               = "shop-staging-front"
  load_balancer_type = "lb11"
  location           = "fsn1"
  labels             = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "hcloud_load_balancer_service" "front__443" {
  provider         = hcloud.fsn1_acc12345
  load_balancer_id = hcloud_load_balancer.front.id
  protocol         = "https"
  listen_port      = 443
  destination_port = 80

  http {
    certificates = [hcloud_managed_certificate.cert.id]
  }
}

resource "hcloud_load_balancer_network" "front" {
  provider         = hcloud.fsn1_acc12345
  load_balancer_id = hcloud_load_balancer.front.id
  network_id       = hcloud_network.net.id
  depends_on       = [hcloud_network_subnet.net__front]
}

resource "hcloud_load_balancer_target" "front__web" {
  provider         = hcloud.fsn1_acc12345
  load_balancer_id = hcloud_load_balancer.front.id
  type             = "server"
  server_id        = hcloud_server.web.id
}
