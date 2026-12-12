# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "proxmox_sdn_applier" "net__removed" {
  provider  = proxmox.pve1_acc12345
  on_create = false
}

resource "proxmox_sdn_zone_simple" "net" {
  provider   = proxmox.pve1_acc12345
  id         = "v656c233"
  depends_on = [proxmox_sdn_applier.net__removed]
}

resource "proxmox_sdn_vnet" "net" {
  provider   = proxmox.pve1_acc12345
  id         = "v656c233"
  zone       = proxmox_sdn_zone_simple.net.id
  alias      = "shop-staging-net"
  depends_on = [proxmox_sdn_applier.net__removed]
}

resource "proxmox_sdn_subnet" "net__front" {
  provider = proxmox.pve1_acc12345
  vnet     = proxmox_sdn_vnet.net.id
  cidr     = "10.0.1.0/24"
}

resource "proxmox_sdn_applier" "net__apply" {
  provider   = proxmox.pve1_acc12345
  depends_on = [proxmox_sdn_vnet.net, proxmox_sdn_subnet.net__front]

  lifecycle {
    replace_triggered_by = [proxmox_sdn_vnet.net, proxmox_sdn_subnet.net__front]
  }
}

resource "proxmox_virtual_environment_cluster_firewall_security_group" "web_fw" {
  provider = proxmox.pve1_acc12345
  name     = "shop-staging3f07cd"

  rule {
    type   = "in"
    action = "ACCEPT"
    proto  = "tcp"
    dport  = "443"
    source = "0.0.0.0/0"
  }

  rule {
    type   = "in"
    action = "ACCEPT"
    proto  = "tcp"
    dport  = "8000:8100"
    source = "10.0.0.0/16"
  }

  rule {
    type   = "out"
    action = "DROP"
    dest   = "0.0.0.0/0"
  }
}

resource "proxmox_virtual_environment_vm" "web" {
  provider   = proxmox.pve1_acc12345
  name       = "shop-staging-web"
  node_name  = "pve1"
  tags       = ["environment-staging", "managed-by-omnikrux", "service-shop"]
  depends_on = [proxmox_sdn_applier.net__apply]

  cpu {
    cores = 2
  }

  memory {
    dedicated = 4096
  }

  disk {
    interface = "scsi0"
    size      = 30
    file_id   = "local:iso/noble.img"
  }

  disk {
    interface   = "scsi1"
    size        = 100
    file_format = "raw"
  }

  network_device {
    bridge   = proxmox_sdn_vnet.net.id
    firewall = true
  }
}

resource "proxmox_virtual_environment_firewall_rules" "web__firewall" {
  provider  = proxmox.pve1_acc12345
  node_name = "pve1"
  vm_id     = proxmox_virtual_environment_vm.web.vm_id

  rule {
    security_group = proxmox_virtual_environment_cluster_firewall_security_group.web_fw.name
  }
}

resource "proxmox_virtual_environment_firewall_options" "web__firewall" {
  provider  = proxmox.pve1_acc12345
  node_name = "pve1"
  vm_id     = proxmox_virtual_environment_vm.web.vm_id
  enabled   = true
}

resource "proxmox_virtual_environment_vm" "copy" {
  provider  = proxmox.pve1_acc12345
  name      = "shop-staging-copy"
  node_name = "pve1"
  tags      = ["environment-staging", "managed-by-omnikrux", "service-shop"]

  clone {
    vm_id = 9000
  }

  cpu {
    cores = 1
  }

  memory {
    dedicated = 2048
  }

  network_device {
    bridge = "vmbr0"
  }
}
