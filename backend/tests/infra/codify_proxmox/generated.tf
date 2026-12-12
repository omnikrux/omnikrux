# Hand-made recording, not read from a real server: what `tofu plan -generate-config-out` writes
# for these resources with bpg/proxmox 0.124.0, shaped after the provider's schema. It proves
# how OmniKrux shapes the code, never what Proxmox answers.

# __generated__ by OpenTofu
resource "proxmox_virtual_environment_vm" "web" {
  description = null
  name        = "web"
  node_name   = "pve1"
  on_boot     = true
  started     = true
  tags        = ["env-prod", "service-shop"]
  template    = false
  vm_id       = 100
  cpu {
    cores   = 2
    sockets = 1
    type    = "qemu64"
  }
  disk {
    datastore_id = "local-lvm"
    interface    = "scsi0"
    size         = 32
  }
  initialization {
    user_account {
      password = "hunter2-proxmox-secret"
      username = "ops"
    }
  }
  memory {
    dedicated = 4096
  }
  network_device {
    bridge   = "vmbr0"
    firewall = false
    model    = "virtio"
  }
}

# __generated__ by OpenTofu
resource "proxmox_virtual_environment_container" "cache" {
  node_name     = "pve1"
  started       = true
  unprivileged  = true
  vm_id         = 101
  cpu {
    cores = 1
  }
  memory {
    dedicated = 1024
  }
}

# __generated__ by OpenTofu
resource "proxmox_sdn_vnet" "shop_net" {
  alias = "shop-net"
  id    = "shopnet"
  zone  = "shop"
}

# __generated__ by OpenTofu
resource "proxmox_sdn_subnet" "shop_subnet" {
  cidr    = "10.0.0.0/24"
  gateway = "10.0.0.1"
  vnet    = "shopnet"
}

# __generated__ by OpenTofu
resource "proxmox_network_linux_bridge" "vmbr0" {
  address   = "192.168.1.10/24"
  gateway   = "192.168.1.1"
  name      = "vmbr0"
  node_name = "pve1"
  ports     = ["eno1"]
}

# __generated__ by OpenTofu
resource "proxmox_virtual_environment_cluster_firewall_security_group" "web" {
  name = "web"
  rule {
    action  = "ACCEPT"
    dport   = "22"
    enabled = true
    proto   = "tcp"
    type    = "in"
  }
  rule {
    action  = "ACCEPT"
    dport   = "443"
    enabled = true
    proto   = "tcp"
    type    = "in"
  }
}

# __generated__ by OpenTofu
resource "proxmox_virtual_environment_firewall_rules" "web_firewall" {
  node_name = "pve1"
  vm_id     = 100
  rule {
    security_group = "web"
  }
}

# __generated__ by OpenTofu
resource "proxmox_virtual_environment_firewall_rules" "cluster" {
  rule {
    action  = "ACCEPT"
    dport   = "8006"
    enabled = true
    proto   = "tcp"
    type    = "in"
  }
}
