# Hand-made recording, not read from a real cloud: what `tofu plan -generate-config-out` writes
# for these resources with hashicorp/google 8.12.0, shaped after the provider's documented
# import output. It proves how OmniKrux shapes the code, never what Google Cloud answers.

# __generated__ by OpenTofu
resource "google_compute_network" "shop_vpc" {
  auto_create_subnetworks                   = false
  bgp_always_compare_med                    = false
  bgp_best_path_selection_mode              = "LEGACY"
  delete_default_routes_on_create           = false
  description                               = ""
  enable_ula_internal_ipv6                  = false
  mtu                                       = 1460
  name                                      = "shop-vpc"
  network_firewall_policy_enforcement_order = "AFTER_CLASSIC_FIREWALL"
  project                                   = "shop-prod-1"
  routing_mode                              = "REGIONAL"
}

# __generated__ by OpenTofu
resource "google_compute_subnetwork" "shop_sub" {
  description              = ""
  ip_cidr_range            = "10.10.0.0/20"
  name                     = "shop-sub"
  network                  = "https://www.googleapis.com/compute/v1/projects/shop-prod-1/global/networks/shop-vpc"
  private_ip_google_access = true
  project                  = "shop-prod-1"
  region                   = "us-central1"
  stack_type               = "IPV4_ONLY"
}

# __generated__ by OpenTofu
resource "google_compute_firewall" "allow_web" {
  description   = ""
  direction     = "INGRESS"
  disabled      = false
  name          = "allow-web"
  network       = "https://www.googleapis.com/compute/v1/projects/shop-prod-1/global/networks/shop-vpc"
  priority      = 1000
  project       = "shop-prod-1"
  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["web"]
  allow {
    ports    = ["443"]
    protocol = "tcp"
  }
}

# __generated__ by OpenTofu
resource "google_compute_instance" "web" {
  can_ip_forward      = false
  deletion_protection = false
  description         = ""
  enable_display      = false
  hostname            = ""
  labels = {
    service = "shop"
  }
  machine_type = "e2-medium"
  metadata = {
    "db-password"    = "G00gleSeeded4417"
    "startup-script" = <<-EOT
      #!/bin/sh
      export DB_PASSWORD=G00gleSeeded4417
    EOT
  }
  name              = "web"
  project           = "shop-prod-1"
  resource_policies = []
  tags              = ["web"]
  zone              = "us-central1-a"
  boot_disk {
    auto_delete = true
    device_name = "persistent-disk-0"
    mode        = "READ_WRITE"
    source      = "https://www.googleapis.com/compute/v1/projects/shop-prod-1/zones/us-central1-a/disks/web"
  }
  network_interface {
    network            = "https://www.googleapis.com/compute/v1/projects/shop-prod-1/global/networks/shop-vpc"
    network_ip         = "10.10.0.2"
    stack_type         = "IPV4_ONLY"
    subnetwork         = "https://www.googleapis.com/compute/v1/projects/shop-prod-1/regions/us-central1/subnetworks/shop-sub"
    subnetwork_project = "shop-prod-1"
  }
}

# __generated__ by OpenTofu
resource "google_compute_disk" "data" {
  description               = ""
  labels = {
    service = "shop"
  }
  name                      = "data"
  physical_block_size_bytes = 4096
  project                   = "shop-prod-1"
  size                      = 100
  type                      = "pd-balanced"
  zone                      = "us-central1-a"
}

# __generated__ by OpenTofu
resource "google_sql_database_instance" "orders_db" {
  database_version    = "POSTGRES_16"
  deletion_protection = true
  instance_type       = "CLOUD_SQL_INSTANCE"
  name                = "orders-db"
  project             = "shop-prod-1"
  region              = "us-central1"
  root_password       = null
  settings {
    activation_policy = "ALWAYS"
    availability_type = "ZONAL"
    disk_size         = 20
    disk_type         = "PD_SSD"
    edition           = "ENTERPRISE"
    tier              = "db-custom-1-3840"
    user_labels = {
      service = "shop"
    }
    ip_configuration {
      ipv4_enabled    = false
      private_network = "projects/shop-prod-1/global/networks/shop-vpc"
    }
  }
}

# __generated__ by OpenTofu
resource "google_storage_bucket" "shop_assets" {
  default_event_based_hold    = false
  enable_object_retention     = false
  force_destroy               = false
  labels = {
    service = "shop"
  }
  location                    = "US-CENTRAL1"
  name                        = "shop-assets"
  project                     = "shop-prod-1"
  public_access_prevention    = "inherited"
  requester_pays              = false
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
}

# __generated__ by OpenTofu
resource "google_container_cluster" "shop_gke" {
  deletion_protection = true
  enable_autopilot    = false
  location            = "us-central1"
  name                = "shop-gke"
  network             = "projects/shop-prod-1/global/networks/shop-vpc"
  networking_mode     = "VPC_NATIVE"
  project             = "shop-prod-1"
  resource_labels = {
    service = "shop"
  }
  subnetwork = "projects/shop-prod-1/regions/us-central1/subnetworks/shop-sub"
}

# __generated__ by OpenTofu
resource "google_dns_managed_zone" "shop_zone" {
  description   = ""
  dns_name      = "shop.example.com."
  force_destroy = false
  labels = {
    service = "shop"
  }
  name       = "shop-zone"
  project    = "shop-prod-1"
  visibility = "public"
}
