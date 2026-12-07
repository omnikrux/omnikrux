# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "google_compute_network" "net" {
  provider                = google.europe_west3_acc12345
  name                    = "shop-staging-net"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "net__front" {
  provider                 = google.europe_west3_acc12345
  name                     = "shop-staging-net-front"
  network                  = google_compute_network.net.id
  ip_cidr_range            = "10.0.1.0/24"
  region                   = "europe-west3"
  private_ip_google_access = false
}

resource "google_compute_subnetwork" "net__back" {
  provider                 = google.europe_west3_acc12345
  name                     = "shop-staging-net-back"
  network                  = google_compute_network.net.id
  ip_cidr_range            = "10.0.2.0/24"
  region                   = "europe-west3"
  private_ip_google_access = true
}

resource "google_compute_firewall" "web_fw" {
  provider      = google.europe_west3_acc12345
  name          = "shop-staging-web-fw"
  network       = google_compute_network.net.id
  priority      = 1000
  target_tags   = ["shop-staging-web-fw"]
  direction     = "INGRESS"
  source_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }
}

resource "google_compute_firewall" "web_fw__2" {
  provider      = google.europe_west3_acc12345
  name          = "shop-staging-web-fw-2"
  network       = google_compute_network.net.id
  priority      = 1010
  target_tags   = ["shop-staging-web-fw"]
  direction     = "INGRESS"
  source_ranges = ["10.0.0.0/16"]

  allow {
    protocol = "tcp"
    ports    = ["8000-8100"]
  }
}

resource "google_compute_firewall" "web_fw__3" {
  provider           = google.europe_west3_acc12345
  name               = "shop-staging-web-fw-3"
  network            = google_compute_network.net.id
  priority           = 1020
  target_tags        = ["shop-staging-web-fw"]
  direction          = "EGRESS"
  destination_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "all"
  }
}

resource "google_compute_instance" "web" {
  provider     = google.europe_west3_acc12345
  name         = "shop-staging-web"
  machine_type = "e2-small"
  zone         = "europe-west3-b"
  tags         = ["shop-staging-web-fw"]
  labels       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 30
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.net__front.id

    access_config {}
  }

  lifecycle {
    ignore_changes = [attached_disk]
  }
}

resource "google_compute_disk" "data" {
  provider                       = google.europe_west3_acc12345
  name                           = "shop-staging-data"
  size                           = 100
  type                           = "pd-balanced"
  zone                           = "europe-west3-b"
  create_snapshot_before_destroy = true
  labels                         = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "google_compute_attached_disk" "data" {
  provider = google.europe_west3_acc12345
  disk     = google_compute_disk.data.id
  instance = google_compute_instance.web.id
}

resource "google_sql_database_instance" "db" {
  provider            = google.europe_west3_acc12345
  name                = "shop-staging-db"
  database_version    = "POSTGRES_16"
  region              = "europe-west3"
  deletion_protection = false

  settings {
    tier            = "db-f1-micro"
    disk_size       = 50
    disk_autoresize = false
    edition         = "ENTERPRISE"
    user_labels     = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

    final_backup_config {
      enabled        = true
      retention_days = 7
    }

    backup_configuration {
      enabled = true

      backup_retention_settings {
        retained_backups = 7
      }
    }

    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.net.id
    }
  }
}

resource "google_sql_user" "db" {
  provider = google.europe_west3_acc12345
  name     = "omnikrux"
  instance = google_sql_database_instance.db.name
  password = var.db__password
}

resource "google_storage_bucket" "files" {
  provider                    = google.europe_west3_acc12345
  name                        = "shop-staging-files"
  location                    = "EUROPE-WEST3"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  versioning {
    enabled = true
  }
}

resource "google_certificate_manager_dns_authorization" "cert__shop_example_com" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-cert-shop-example-com"
  domain   = "shop.example.com"
}

resource "google_certificate_manager_certificate" "cert" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-cert"
  labels   = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  managed {
    domains            = ["shop.example.com"]
    dns_authorizations = [google_certificate_manager_dns_authorization.cert__shop_example_com.id]
  }
}

resource "google_compute_instance_group" "front__europe_west3_b" {
  provider  = google.europe_west3_acc12345
  name      = "shop-staging-front-europe-west3-b"
  zone      = "europe-west3-b"
  instances = [google_compute_instance.web.self_link]

  named_port {
    name = "http"
    port = 80
  }
}

resource "google_compute_health_check" "front" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-front-check"

  tcp_health_check {
    port = 80
  }
}

resource "google_compute_backend_service" "front" {
  provider              = google.europe_west3_acc12345
  name                  = "shop-staging-front-backend"
  protocol              = "HTTP"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  health_checks         = [google_compute_health_check.front.id]

  backend {
    group          = google_compute_instance_group.front__europe_west3_b.id
    balancing_mode = "UTILIZATION"
  }
}

resource "google_compute_url_map" "front" {
  provider        = google.europe_west3_acc12345
  name            = "shop-staging-front"
  default_service = google_compute_backend_service.front.id
}

resource "google_compute_target_http_proxy" "front__80" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-front-80"
  url_map  = google_compute_url_map.front.id
}

resource "google_compute_global_forwarding_rule" "front" {
  provider              = google.europe_west3_acc12345
  name                  = "shop-staging-front"
  target                = google_compute_target_http_proxy.front__80.id
  port_range            = "80"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  labels                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "google_certificate_manager_certificate_map" "front__443" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-front-443"
}

resource "google_certificate_manager_certificate_map_entry" "front__443" {
  provider     = google.europe_west3_acc12345
  name         = "shop-staging-front-443"
  map          = google_certificate_manager_certificate_map.front__443.name
  certificates = [google_certificate_manager_certificate.cert.id]
  matcher      = "PRIMARY"
}

resource "google_compute_target_https_proxy" "front__443" {
  provider        = google.europe_west3_acc12345
  name            = "shop-staging-front-443"
  url_map         = google_compute_url_map.front.id
  certificate_map = "//certificatemanager.googleapis.com/${google_certificate_manager_certificate_map.front__443.id}"
}

resource "google_compute_global_forwarding_rule" "front__443" {
  provider              = google.europe_west3_acc12345
  name                  = "shop-staging-front-443"
  target                = google_compute_target_https_proxy.front__443.id
  port_range            = "443"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  labels                = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "google_dns_managed_zone" "zone" {
  provider = google.europe_west3_acc12345
  name     = "shop-staging-zone"
  dns_name = "example.com."
  labels   = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "google_dns_record_set" "zone__shop_A" {
  provider     = google.europe_west3_acc12345
  name         = "shop.example.com."
  managed_zone = google_dns_managed_zone.zone.name
  type         = "A"
  ttl          = 300
  rrdatas      = ["192.0.2.10"]
}

resource "google_container_cluster" "cluster" {
  provider                 = google.europe_west3_acc12345
  name                     = "shop-staging-cluster"
  location                 = "europe-west3"
  min_master_version       = "1.33"
  network                  = google_compute_network.net.id
  subnetwork               = google_compute_subnetwork.net__front.id
  initial_node_count       = 1
  remove_default_node_pool = true
  deletion_protection      = false
  resource_labels          = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "google_container_node_pool" "cluster__main" {
  provider           = google.europe_west3_acc12345
  name               = "main"
  cluster            = google_container_cluster.cluster.id
  initial_node_count = 1

  node_config {
    machine_type = "e2-medium"
  }

  autoscaling {
    min_node_count = 1
    max_node_count = 3
  }
}
