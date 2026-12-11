# Hand-made recording, not read from a real cloud: what `tofu plan -generate-config-out` writes
# for these resources with oracle/oci 9.14.0, shaped after the provider's documented resource
# arguments. It proves how OmniKrux shapes the code, never what Oracle Cloud answers.

# __generated__ by OpenTofu
resource "oci_core_vcn" "shared_vcn" {
  byoipv6cidr_details              = []
  cidr_blocks                      = ["10.0.0.0/16"]
  compartment_id                   = "ocid1.compartment.oc1..network"
  defined_tags                     = {}
  display_name                     = "shared-vcn"
  dns_label                        = "shared"
  freeform_tags                    = {}
  ipv6private_cidr_blocks          = []
  is_ipv6enabled                   = false
  is_oracle_gua_allocation_enabled = null
  security_attributes              = {}
}

# __generated__ by OpenTofu
resource "oci_core_subnet" "prod_subnet" {
  cidr_block                 = "10.0.1.0/24"
  compartment_id             = "ocid1.compartment.oc1..network"
  defined_tags               = {}
  dhcp_options_id            = "ocid1.dhcpoptions.oc1.eu-frankfurt-1.default"
  display_name               = "prod-subnet"
  dns_label                  = null
  freeform_tags              = {}
  ipv6cidr_blocks            = []
  prohibit_internet_ingress  = false
  prohibit_public_ip_on_vnic = false
  route_table_id             = "ocid1.routetable.oc1.eu-frankfurt-1.default"
  security_list_ids          = ["ocid1.securitylist.oc1.eu-frankfurt-1.web"]
  vcn_id                     = "ocid1.vcn.oc1.eu-frankfurt-1.shared"
}

# __generated__ by OpenTofu
resource "oci_core_subnet" "dev_subnet" {
  cidr_block                 = "10.0.2.0/24"
  compartment_id             = "ocid1.compartment.oc1..network"
  defined_tags               = {}
  dhcp_options_id            = "ocid1.dhcpoptions.oc1.eu-frankfurt-1.default"
  display_name               = "dev-subnet"
  dns_label                  = null
  freeform_tags              = {}
  ipv6cidr_blocks            = []
  prohibit_internet_ingress  = true
  prohibit_public_ip_on_vnic = true
  route_table_id             = "ocid1.routetable.oc1.eu-frankfurt-1.default"
  security_list_ids          = ["ocid1.securitylist.oc1.eu-frankfurt-1.web"]
  vcn_id                     = "ocid1.vcn.oc1.eu-frankfurt-1.shared"
}

# __generated__ by OpenTofu
resource "oci_core_security_list" "web_sl" {
  compartment_id = "ocid1.compartment.oc1..network"
  defined_tags   = {}
  display_name   = "web-sl"
  freeform_tags  = {}
  vcn_id         = "ocid1.vcn.oc1.eu-frankfurt-1.shared"
  egress_security_rules {
    description      = null
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "all"
    stateless        = false
  }
  ingress_security_rules {
    description = null
    protocol    = "6"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    stateless   = false
    tcp_options {
      max = 443
      min = 443
    }
  }
}

# __generated__ by OpenTofu
resource "oci_core_instance" "web" {
  availability_domain = "Uocm:EU-FRANKFURT-1-AD-1"
  compartment_id      = "ocid1.compartment.oc1..shopprod"
  defined_tags        = {}
  display_name        = "web"
  extended_metadata   = {}
  fault_domain        = "FAULT-DOMAIN-1"
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  metadata = {
    app_init            = "DB_HOST=orders;DB_PASS=0racleSeeded7731"
    ssh_authorized_keys = "ssh-ed25519 AAAAC3Nz shop"
    user_data           = "0racleSeeded7731"
  }
  shape = "VM.Standard.E4.Flex"
  state = "RUNNING"
  create_vnic_details {
    assign_public_ip = "true"
    display_name     = "web"
    hostname_label   = "web"
    subnet_id        = "ocid1.subnet.oc1.eu-frankfurt-1.prod"
  }
  shape_config {
    memory_in_gbs = 16
    ocpus         = 1
  }
  source_details {
    boot_volume_size_in_gbs = "50"
    source_id               = "ocid1.image.oc1.eu-frankfurt-1.oraclelinux9"
    source_type             = "image"
  }
}

# __generated__ by OpenTofu
resource "oci_core_volume" "web_data" {
  availability_domain = "Uocm:EU-FRANKFURT-1-AD-1"
  compartment_id      = "ocid1.compartment.oc1..shopprod"
  defined_tags        = {}
  display_name        = "web-data"
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  is_auto_tune_enabled = false
  size_in_gbs          = "100"
  vpus_per_gb          = "10"
}

# __generated__ by OpenTofu
resource "oci_database_autonomous_database" "orders_db" {
  admin_password           = null # sensitive
  compartment_id           = "ocid1.compartment.oc1..shopprod"
  compute_count            = 2
  compute_model            = "ECPU"
  data_storage_size_in_tbs = 1
  db_name                  = "orders"
  db_version               = "23ai"
  db_workload              = "OLTP"
  defined_tags             = {}
  display_name             = "orders-db"
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  is_auto_scaling_enabled     = false
  is_mtls_connection_required = true
  license_model               = "LICENSE_INCLUDED"
  subnet_id                   = "ocid1.subnet.oc1.eu-frankfurt-1.prod"
}

# __generated__ by OpenTofu
resource "oci_objectstorage_bucket" "shop_assets" {
  access_type    = "ObjectRead"
  auto_tiering   = "Disabled"
  compartment_id = "ocid1.compartment.oc1..shopprod"
  defined_tags   = {}
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  metadata              = {}
  name                  = "shop-assets"
  namespace             = "shopns"
  object_events_enabled = false
  storage_tier          = "Standard"
  versioning            = "Disabled"
}

# __generated__ by OpenTofu
resource "oci_containerengine_cluster" "shop_oke" {
  compartment_id = "ocid1.compartment.oc1..shopprod"
  defined_tags   = {}
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  kubernetes_version = "v1.31.1"
  name               = "shop-oke"
  type               = "BASIC_CLUSTER"
  vcn_id             = "ocid1.vcn.oc1.eu-frankfurt-1.shared"
  endpoint_config {
    is_public_ip_enabled = true
    nsg_ids              = []
    subnet_id            = "ocid1.subnet.oc1.eu-frankfurt-1.prod"
  }
}

# __generated__ by OpenTofu
resource "oci_dns_zone" "shop_zone" {
  compartment_id = "ocid1.compartment.oc1..shopprod"
  defined_tags   = {}
  freeform_tags = {
    env     = "prod"
    service = "shop"
  }
  name      = "shop.example.com"
  scope     = "GLOBAL"
  zone_type = "PRIMARY"
}

# __generated__ by OpenTofu
resource "oci_mysql_mysql_db_system" "dev_db" {
  admin_password          = null # sensitive
  admin_username          = null
  availability_domain     = "Uocm:EU-FRANKFURT-1-AD-1"
  compartment_id          = "ocid1.compartment.oc1..shopdev"
  data_storage_size_in_gb = 50
  defined_tags            = {}
  display_name            = "dev-db"
  freeform_tags = {
    env     = "dev"
    service = "shop"
  }
  mysql_version = "8.4.0"
  shape_name    = "MySQL.2"
  subnet_id     = "ocid1.subnet.oc1.eu-frankfurt-1.dev"
}
