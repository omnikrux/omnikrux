# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "oci_core_vcn" "net" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  display_name   = "shop-staging-net"
  cidr_blocks    = ["10.0.0.0/16"]
}

resource "oci_core_internet_gateway" "net" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  vcn_id         = oci_core_vcn.net.id
  display_name   = "shop-staging-net-gateway"
}

resource "oci_core_route_table" "net" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  vcn_id         = oci_core_vcn.net.id
  display_name   = "shop-staging-net-public"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.net.id
  }
}

resource "oci_core_subnet" "net__front" {
  provider                   = oci.eu_frankfurt_1_acc12345
  compartment_id             = var.scope_acc12345_6789
  freeform_tags              = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  vcn_id                     = oci_core_vcn.net.id
  display_name               = "shop-staging-net-front"
  cidr_block                 = "10.0.1.0/24"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.net.id
}

resource "oci_core_subnet" "net__back" {
  provider                   = oci.eu_frankfurt_1_acc12345
  compartment_id             = var.scope_acc12345_6789
  freeform_tags              = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  vcn_id                     = oci_core_vcn.net.id
  display_name               = "shop-staging-net-back"
  cidr_block                 = "10.0.2.0/24"
  prohibit_public_ip_on_vnic = true
}

resource "oci_core_network_security_group" "web_fw" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  vcn_id         = oci_core_vcn.net.id
  display_name   = "shop-staging-web-fw"
}

resource "oci_core_network_security_group_security_rule" "web_fw__1" {
  provider                  = oci.eu_frankfurt_1_acc12345
  network_security_group_id = oci_core_network_security_group.web_fw.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = "0.0.0.0/0"
  source_type               = "CIDR_BLOCK"

  tcp_options {
    destination_port_range {
      min = 443
      max = 443
    }
  }
}

resource "oci_core_network_security_group_security_rule" "web_fw__2" {
  provider                  = oci.eu_frankfurt_1_acc12345
  network_security_group_id = oci_core_network_security_group.web_fw.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = "10.0.0.0/16"
  source_type               = "CIDR_BLOCK"

  tcp_options {
    destination_port_range {
      min = 8000
      max = 8100
    }
  }
}

resource "oci_core_network_security_group_security_rule" "web_fw__3" {
  provider                  = oci.eu_frankfurt_1_acc12345
  network_security_group_id = oci_core_network_security_group.web_fw.id
  direction                 = "EGRESS"
  protocol                  = "all"
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
}

data "oci_identity_availability_domains" "_shared_eu_frankfurt_1_acc12345" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
}

resource "oci_core_instance" "web" {
  provider            = oci.eu_frankfurt_1_acc12345
  compartment_id      = var.scope_acc12345_6789
  freeform_tags       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  display_name        = "shop-staging-web"
  availability_domain = data.oci_identity_availability_domains._shared_eu_frankfurt_1_acc12345.availability_domains[0].name
  shape               = "VM.Standard.E4.Flex"

  shape_config {
    ocpus         = 1
    memory_in_gbs = 8
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.net__front.id
    assign_public_ip = true
    nsg_ids          = [oci_core_network_security_group.web_fw.id]
  }

  source_details {
    source_type             = "image"
    source_id               = "ocid1.image.oc1..aaa"
    boot_volume_size_in_gbs = 30
  }
}

resource "oci_core_volume" "data" {
  provider            = oci.eu_frankfurt_1_acc12345
  compartment_id      = var.scope_acc12345_6789
  freeform_tags       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  display_name        = "shop-staging-data"
  availability_domain = data.oci_identity_availability_domains._shared_eu_frankfurt_1_acc12345.availability_domains[0].name
  size_in_gbs         = 100
}

resource "oci_core_volume_attachment" "data" {
  provider        = oci.eu_frankfurt_1_acc12345
  attachment_type = "paravirtualized"
  instance_id     = oci_core_instance.web.id
  volume_id       = oci_core_volume.data.id
}

resource "oci_mysql_mysql_db_system" "db" {
  provider                = oci.eu_frankfurt_1_acc12345
  compartment_id          = var.scope_acc12345_6789
  freeform_tags           = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  display_name            = "shop-staging-db"
  availability_domain     = data.oci_identity_availability_domains._shared_eu_frankfurt_1_acc12345.availability_domains[0].name
  subnet_id               = oci_core_subnet.net__back.id
  shape_name              = "MySQL.Free"
  mysql_version           = "8.4"
  data_storage_size_in_gb = 50
  admin_username          = "omnikrux"
  admin_password          = var.db__password

  backup_policy {
    is_enabled        = true
    retention_in_days = 7
  }

  deletion_policy {
    final_backup               = "REQUIRE_FINAL_BACKUP"
    automatic_backup_retention = "RETAIN"
    is_delete_protected        = false
  }
}

data "oci_objectstorage_namespace" "_shared_eu_frankfurt_1_acc12345" {
  provider = oci.eu_frankfurt_1_acc12345
}

resource "oci_objectstorage_bucket" "files" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  namespace      = data.oci_objectstorage_namespace._shared_eu_frankfurt_1_acc12345.namespace
  name           = "shop-staging-files"
  access_type    = "NoPublicAccess"
  versioning     = "Enabled"
}

resource "oci_certificates_management_certificate" "cert" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  name           = "shop-staging-cert"

  certificate_config {
    config_type                     = "ISSUED_BY_INTERNAL_CA"
    certificate_profile_type        = "TLS_SERVER"
    issuer_certificate_authority_id = "ocid1.certificateauthority.oc1..aaa"

    subject {
      common_name = "shop.example.com"
    }

    subject_alternative_names {
      type  = "DNS"
      value = "shop.example.com"
    }
  }
}

resource "oci_load_balancer_load_balancer" "front" {
  provider                   = oci.eu_frankfurt_1_acc12345
  compartment_id             = var.scope_acc12345_6789
  freeform_tags              = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  display_name               = "shop-staging-front"
  shape                      = "flexible"
  subnet_ids                 = [oci_core_subnet.net__front.id]
  network_security_group_ids = [oci_core_network_security_group.web_fw.id]

  shape_details {
    minimum_bandwidth_in_mbps = 10
    maximum_bandwidth_in_mbps = 10
  }
}

resource "oci_load_balancer_backend_set" "front__80" {
  provider         = oci.eu_frankfurt_1_acc12345
  load_balancer_id = oci_load_balancer_load_balancer.front.id
  name             = "port-80"
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol = "TCP"
    port     = 80
  }
}

resource "oci_load_balancer_backend" "front__80_web" {
  provider         = oci.eu_frankfurt_1_acc12345
  load_balancer_id = oci_load_balancer_load_balancer.front.id
  backendset_name  = oci_load_balancer_backend_set.front__80.name
  ip_address       = oci_core_instance.web.private_ip
  port             = 80
}

resource "oci_load_balancer_listener" "front__80" {
  provider                 = oci.eu_frankfurt_1_acc12345
  load_balancer_id         = oci_load_balancer_load_balancer.front.id
  name                     = "port-80"
  default_backend_set_name = oci_load_balancer_backend_set.front__80.name
  port                     = 80
  protocol                 = "HTTP"
}

resource "oci_load_balancer_backend_set" "front__443" {
  provider         = oci.eu_frankfurt_1_acc12345
  load_balancer_id = oci_load_balancer_load_balancer.front.id
  name             = "port-443"
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol = "TCP"
    port     = 80
  }
}

resource "oci_load_balancer_backend" "front__443_web" {
  provider         = oci.eu_frankfurt_1_acc12345
  load_balancer_id = oci_load_balancer_load_balancer.front.id
  backendset_name  = oci_load_balancer_backend_set.front__443.name
  ip_address       = oci_core_instance.web.private_ip
  port             = 80
}

resource "oci_load_balancer_listener" "front__443" {
  provider                 = oci.eu_frankfurt_1_acc12345
  load_balancer_id         = oci_load_balancer_load_balancer.front.id
  name                     = "port-443"
  default_backend_set_name = oci_load_balancer_backend_set.front__443.name
  port                     = 443
  protocol                 = "HTTP"

  ssl_configuration {
    certificate_ids         = [oci_certificates_management_certificate.cert.id]
    verify_peer_certificate = false
  }
}

resource "oci_dns_zone" "zone" {
  provider       = oci.eu_frankfurt_1_acc12345
  compartment_id = var.scope_acc12345_6789
  freeform_tags  = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  name           = "example.com"
  zone_type      = "PRIMARY"
}

resource "oci_dns_rrset" "zone__shop_A" {
  provider        = oci.eu_frankfurt_1_acc12345
  zone_name_or_id = oci_dns_zone.zone.id
  domain          = "shop.example.com"
  rtype           = "A"

  items {
    domain = "shop.example.com"
    rtype  = "A"
    ttl    = 300
    rdata  = "192.0.2.10"
  }
}

resource "oci_containerengine_cluster" "cluster" {
  provider           = oci.eu_frankfurt_1_acc12345
  compartment_id     = var.scope_acc12345_6789
  freeform_tags      = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  name               = "shop-staging-cluster"
  vcn_id             = oci_core_vcn.net.id
  kubernetes_version = "v1.33"

  endpoint_config {
    subnet_id = oci_core_subnet.net__front.id
  }
}

resource "oci_containerengine_node_pool" "cluster__main" {
  provider           = oci.eu_frankfurt_1_acc12345
  compartment_id     = var.scope_acc12345_6789
  freeform_tags      = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
  cluster_id         = oci_containerengine_cluster.cluster.id
  name               = "main"
  kubernetes_version = "v1.33"
  node_shape         = "VM.Standard.E4.Flex"

  node_shape_config {
    ocpus         = 1
    memory_in_gbs = 8
  }

  node_source_details {
    source_type = "IMAGE"
    image_id    = "ocid1.image.oc1..node"
  }

  node_config_details {
    size = 1

    placement_configs {
      availability_domain = data.oci_identity_availability_domains._shared_eu_frankfurt_1_acc12345.availability_domains[0].name
      subnet_id           = oci_core_subnet.net__front.id
    }
  }
}
