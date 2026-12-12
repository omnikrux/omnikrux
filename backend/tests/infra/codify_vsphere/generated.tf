# Hand-made recording, not read from a real server: what `tofu plan -generate-config-out` writes
# for these resources with hashicorp/vsphere 2.18.0, shaped after the provider's schema. It proves
# how OmniKrux shapes the code, never what vCenter answers.

# __generated__ by OpenTofu
resource "vsphere_virtual_machine" "web" {
  datastore_id     = "datastore-1"
  firmware         = "efi"
  folder           = "shop"
  guest_id         = "ubuntu64Guest"
  memory           = 4096
  name             = "web"
  num_cpus         = 2
  resource_pool_id = "resgroup-8"
  scsi_type        = "pvscsi"
  sync_time_with_host = null
  disk {
    label            = "disk0"
    size             = 40
    thin_provisioned = true
    unit_number      = 0
  }
  disk {
    label            = "disk1"
    size             = 100
    thin_provisioned = true
    unit_number      = 1
  }
  network_interface {
    adapter_type = "vmxnet3"
    network_id   = "dvportgroup-21"
  }
}

# __generated__ by OpenTofu
resource "vsphere_virtual_machine" "db" {
  datastore_id     = "datastore-1"
  firmware         = "efi"
  folder           = "shop"
  guest_id         = "ubuntu64Guest"
  memory           = 4096
  name             = "db"
  num_cpus         = 2
  resource_pool_id = "resgroup-8"
  scsi_type        = "pvscsi"
  sync_time_with_host = null
  extra_config = {
    "guestinfo.password" = "hunter2-guest-secret"
  }
  disk {
    label            = "disk0"
    size             = 60
    thin_provisioned = true
    unit_number      = 0
  }
  network_interface {
    adapter_type = "vmxnet3"
    network_id   = "dvportgroup-21"
  }
}

# __generated__ by OpenTofu
resource "vsphere_virtual_machine" "old" {
  datastore_id     = "datastore-1"
  firmware         = "efi"
  guest_id         = "ubuntu64Guest"
  memory           = 4096
  name             = "old"
  num_cpus         = 2
  resource_pool_id = "resgroup-8"
  scsi_type        = "pvscsi"
  sync_time_with_host = null
  disk {
    label            = "disk0"
    size             = 20
    thin_provisioned = true
    unit_number      = 0
  }
  network_interface {
    adapter_type = "vmxnet3"
    network_id   = "dvportgroup-21"
  }
}

# __generated__ by OpenTofu
resource "vsphere_distributed_port_group" "shop_net" {
  distributed_virtual_switch_uuid = "50 2a"
  name                            = "shop-net"
  vlan_id                         = 40
}
