# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "vsphere_distributed_port_group" "net" {
  provider                        = vsphere.Lab_acc12345
  name                            = "shop-staging-net"
  distributed_virtual_switch_uuid = "50 2a"
}

data "vsphere_datacenter" "_shared_Lab_acc12345" {
  provider = vsphere.Lab_acc12345
  name     = "Lab"
}

data "vsphere_virtual_machine" "_shared_Lab_acc12345_web" {
  provider      = vsphere.Lab_acc12345
  name          = "ubuntu-24"
  datacenter_id = data.vsphere_datacenter._shared_Lab_acc12345.id
}

resource "vsphere_virtual_machine" "web" {
  provider         = vsphere.Lab_acc12345
  name             = "shop-staging-web"
  num_cpus         = 2
  memory           = 4096
  guest_id         = data.vsphere_virtual_machine._shared_Lab_acc12345_web.guest_id
  scsi_type        = data.vsphere_virtual_machine._shared_Lab_acc12345_web.scsi_type
  firmware         = data.vsphere_virtual_machine._shared_Lab_acc12345_web.firmware
  resource_pool_id = "resgroup-8"
  datastore_id     = "datastore-1"

  clone {
    template_uuid = data.vsphere_virtual_machine._shared_Lab_acc12345_web.id
  }

  network_interface {
    network_id = vsphere_distributed_port_group.net.id
  }

  disk {
    label            = "disk0"
    unit_number      = 0
    size             = 40
    thin_provisioned = data.vsphere_virtual_machine._shared_Lab_acc12345_web.disks[0].thin_provisioned
  }

  disk {
    label       = "disk1"
    unit_number = 1
    size        = 100
  }
}

data "vsphere_virtual_machine" "_shared_Lab_acc12345_copy" {
  provider      = vsphere.Lab_acc12345
  name          = "ubuntu-24"
  datacenter_id = data.vsphere_datacenter._shared_Lab_acc12345.id
}

resource "vsphere_virtual_machine" "copy" {
  provider         = vsphere.Lab_acc12345
  name             = "shop-staging-copy"
  num_cpus         = 1
  memory           = 2048
  guest_id         = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.guest_id
  scsi_type        = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.scsi_type
  firmware         = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.firmware
  resource_pool_id = "resgroup-8"
  datastore_id     = "datastore-1"

  clone {
    template_uuid = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.id
  }

  network_interface {
    network_id = vsphere_distributed_port_group.net.id
  }

  disk {
    label            = "disk0"
    unit_number      = 0
    size             = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.disks[0].size
    thin_provisioned = data.vsphere_virtual_machine._shared_Lab_acc12345_copy.disks[0].thin_provisioned
  }
}
