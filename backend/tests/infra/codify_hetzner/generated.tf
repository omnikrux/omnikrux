# Hand-made recording, not read from a real cloud: what `tofu plan -generate-config-out` writes
# for these resources with hetznercloud/hcloud 1.70.2, shaped after the provider's documented
# resource arguments. It proves how OmniKrux shapes the code, never what Hetzner answers.

# __generated__ by OpenTofu
resource "hcloud_server" "web_1" {
  allow_deprecated_images  = null
  backups                  = false
  datacenter               = null
  delete_protection        = false
  firewall_ids             = [41]
  image                    = "ubuntu-24.04"
  keep_disk                = null
  labels                   = {
    environment = "prod"
    service     = "shop"
  }
  location                 = "fsn1"
  name                     = "web-1"
  placement_group_id       = null
  rebuild_protection       = false
  server_type              = "cx22"
  shutdown_before_deletion = false
  ssh_keys                 = null
  user_data                = "token=hunter2-hetzner-secret"
}

# __generated__ by OpenTofu
resource "hcloud_volume" "web_data" {
  delete_protection = false
  format            = "ext4"
  labels            = {}
  name              = "web-data"
  server_id         = 11
  size              = 20
}

# __generated__ by OpenTofu
resource "hcloud_volume" "leftover" {
  delete_protection = false
  format            = "xfs"
  labels            = {}
  location          = "fsn1"
  name              = "leftover"
  size              = 50
}

# __generated__ by OpenTofu
resource "hcloud_network" "shop_net" {
  delete_protection        = false
  expose_routes_to_vswitch = false
  ip_range                 = "10.0.0.0/16"
  labels                   = {}
  name                     = "shop-net"
}

# __generated__ by OpenTofu
resource "hcloud_network_subnet" "shop_subnet" {
  ip_range     = "10.0.1.0/24"
  network_id   = 31
  network_zone = "eu-central"
  type         = "cloud"
}

# __generated__ by OpenTofu
resource "hcloud_firewall" "web_fw" {
  labels = {}
  name   = "web-fw"
  rule {
    description     = null
    destination_ips = []
    direction       = "in"
    port            = "22"
    protocol        = "tcp"
    source_ips      = ["0.0.0.0/0", "::/0"]
  }
}

# __generated__ by OpenTofu
resource "hcloud_load_balancer" "shop_lb" {
  delete_protection  = false
  labels             = {}
  load_balancer_type = "lb11"
  location           = "fsn1"
  name               = "shop-lb"
  network_zone       = null
}

# __generated__ by OpenTofu
resource "hcloud_load_balancer_service" "shop_service" {
  destination_port = 8080
  listen_port      = 80
  load_balancer_id = "51"
  protocol         = "http"
  proxyprotocol    = false
}

# __generated__ by OpenTofu
resource "hcloud_load_balancer_target" "shop_target" {
  load_balancer_id = 51
  server_id        = 11
  type             = "server"
  use_private_ip   = false
}

# __generated__ by OpenTofu
resource "hcloud_managed_certificate" "shop_cert" {
  domain_names = ["shop.example"]
  labels       = {}
  name         = "shop-cert"
}

# __generated__ by OpenTofu
resource "hcloud_ssh_key" "deploy" {
  labels     = {}
  name       = "deploy"
  public_key = "ssh-ed25519 AAAA"
}
