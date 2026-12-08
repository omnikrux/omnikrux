# __generated__ by OpenTofu
# Please review these resources and move them into your main configuration files.

# __generated__ by OpenTofu
resource "aws_security_group" "sg_6738" {
  description = "default VPC security group"
  egress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 0
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "-1"
    security_groups  = []
    self             = false
    to_port          = 0
  }]
  ingress                = []
  name                   = "default"
  name_prefix            = ""
  region                 = "us-east-1"
  revoke_rules_on_delete = null
  tags                   = {}
  tags_all               = {}
  vpc_id                 = "vpc-6a8195675ea0737c2"
}

# __generated__ by OpenTofu
resource "aws_subnet" "subnet_82de" {
  assign_ipv6_address_on_creation                = false
  availability_zone                              = "us-east-1a"
  availability_zone_id                           = "use1-az6"
  cidr_block                                     = "172.31.0.0/20"
  customer_owned_ipv4_pool                       = ""
  enable_dns64                                   = false
  enable_lni_at_device_index                     = 0
  enable_resource_name_dns_a_record_on_launch    = false
  enable_resource_name_dns_aaaa_record_on_launch = false
  ipv4_ipam_pool_id                              = null
  ipv4_netmask_length                            = null
  ipv6_cidr_block                                = ""
  ipv6_ipam_pool_id                              = null
  ipv6_native                                    = false
  ipv6_netmask_length                            = null
  map_customer_owned_ip_on_launch                = false
  map_public_ip_on_launch                        = true
  outpost_arn                                    = ""
  private_dns_hostname_type_on_launch            = "ip-name"
  region                                         = "us-east-1"
  tags                                           = {}
  tags_all                                       = {}
  vpc_id                                         = "vpc-6a8195675ea0737c2"
}

# __generated__ by OpenTofu
resource "aws_subnet" "subnet_c95e" {
  assign_ipv6_address_on_creation                = false
  availability_zone                              = "us-east-1a"
  availability_zone_id                           = "use1-az6"
  cidr_block                                     = "10.0.0.0/20"
  customer_owned_ipv4_pool                       = ""
  enable_dns64                                   = false
  enable_lni_at_device_index                     = 0
  enable_resource_name_dns_a_record_on_launch    = false
  enable_resource_name_dns_aaaa_record_on_launch = false
  ipv4_ipam_pool_id                              = null
  ipv4_netmask_length                            = null
  ipv6_cidr_block                                = ""
  ipv6_ipam_pool_id                              = null
  ipv6_native                                    = false
  ipv6_netmask_length                            = null
  map_customer_owned_ip_on_launch                = false
  map_public_ip_on_launch                        = false
  outpost_arn                                    = ""
  private_dns_hostname_type_on_launch            = "ip-name"
  region                                         = "us-east-1"
  tags = {
    Name = "acme-main-a"
  }
  tags_all = {
    Name = "acme-main-a"
  }
  vpc_id = "vpc-e808d803bd8b5fa48"
}

# __generated__ by OpenTofu
resource "aws_security_group" "sg_4c92" {
  description = "default VPC security group"
  egress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 0
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "-1"
    security_groups  = []
    self             = false
    to_port          = 0
  }]
  ingress                = []
  name                   = "default"
  name_prefix            = ""
  region                 = "us-east-1"
  revoke_rules_on_delete = null
  tags                   = {}
  tags_all               = {}
  vpc_id                 = "vpc-e808d803bd8b5fa48"
}

# __generated__ by OpenTofu
resource "aws_ebs_volume" "vol_3506" {
  availability_zone          = "us-east-1b"
  encrypted                  = false
  final_snapshot             = null
  iops                       = 0
  kms_key_id                 = ""
  multi_attach_enabled       = false
  outpost_arn                = ""
  region                     = "us-east-1"
  size                       = 8
  snapshot_id                = ""
  tags                       = {}
  tags_all                   = {}
  throughput                 = 0
  type                       = "gp2"
  volume_initialization_rate = 0
}

# __generated__ by OpenTofu
resource "aws_subnet" "subnet_4ac9" {
  assign_ipv6_address_on_creation                = false
  availability_zone                              = "us-east-1b"
  availability_zone_id                           = "use1-az1"
  cidr_block                                     = "172.31.16.0/20"
  customer_owned_ipv4_pool                       = ""
  enable_dns64                                   = false
  enable_lni_at_device_index                     = 0
  enable_resource_name_dns_a_record_on_launch    = false
  enable_resource_name_dns_aaaa_record_on_launch = false
  ipv4_ipam_pool_id                              = null
  ipv4_netmask_length                            = null
  ipv6_cidr_block                                = ""
  ipv6_ipam_pool_id                              = null
  ipv6_native                                    = false
  ipv6_netmask_length                            = null
  map_customer_owned_ip_on_launch                = false
  map_public_ip_on_launch                        = true
  outpost_arn                                    = ""
  private_dns_hostname_type_on_launch            = "ip-name"
  region                                         = "us-east-1"
  tags                                           = {}
  tags_all                                       = {}
  vpc_id                                         = "vpc-6a8195675ea0737c2"
}

# __generated__ by OpenTofu
resource "aws_security_group" "sg_8b73" {
  description = "launch-wizard-3"
  egress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 0
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "-1"
    security_groups  = []
    self             = false
    to_port          = 0
  }]
  ingress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 22
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "tcp"
    security_groups  = []
    self             = false
    to_port          = 22
    }, {
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 3389
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "tcp"
    security_groups  = []
    self             = false
    to_port          = 3389
  }]
  name                   = "launch-wizard-3"
  name_prefix            = ""
  region                 = "us-east-1"
  revoke_rules_on_delete = null
  tags                   = {}
  tags_all               = {}
  vpc_id                 = "vpc-e808d803bd8b5fa48"
}

# __generated__ by OpenTofu
resource "aws_ebs_volume" "vol_7037" {
  availability_zone          = "us-east-1a"
  encrypted                  = false
  final_snapshot             = null
  iops                       = 0
  kms_key_id                 = ""
  multi_attach_enabled       = false
  outpost_arn                = ""
  region                     = "us-east-1"
  size                       = 8
  snapshot_id                = ""
  tags                       = {}
  tags_all                   = {}
  throughput                 = 0
  type                       = "gp2"
  volume_initialization_rate = 0
}

# __generated__ by OpenTofu
resource "aws_iam_role" "r_acme_app" {
  assume_role_policy = jsonencode({
    Statement = [{
      Action = "sts:AssumeRole"
      Effect = "Allow"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
    }]
    Version = "2012-10-17"
  })
  description           = ""
  force_detach_policies = false
  max_session_duration  = 3600
  name                  = "acme-app"
  name_prefix           = ""
  path                  = "/"
  permissions_boundary  = ""
  tags                  = {}
  tags_all              = {}
}

# __generated__ by OpenTofu
resource "aws_security_group" "sg_c76a" {
  description = "acme-web"
  egress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 0
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "-1"
    security_groups  = []
    self             = false
    to_port          = 0
  }]
  ingress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 443
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "tcp"
    security_groups  = []
    self             = false
    to_port          = 443
  }]
  name                   = "acme-web"
  name_prefix            = ""
  region                 = "us-east-1"
  revoke_rules_on_delete = null
  tags = {
    env     = "prod"
    service = "checkout"
  }
  tags_all = {
    env     = "prod"
    service = "checkout"
  }
  vpc_id = "vpc-e808d803bd8b5fa48"
}

# __generated__ by OpenTofu
resource "aws_db_instance" "db_acme_orders" {
  allocated_storage                     = 20
  allow_major_version_upgrade           = null
  apply_immediately                     = null
  auto_minor_version_upgrade            = true
  availability_zone                     = "us-east-1a"
  backup_retention_period               = 1
  backup_target                         = ""
  backup_window                         = "13:14-13:44"
  ca_cert_identifier                    = "rds-ca-default"
  character_set_name                    = ""
  copy_tags_to_snapshot                 = false
  custom_iam_instance_profile           = ""
  customer_owned_ip_enabled             = false
  database_insights_mode                = ""
  db_name                               = ""
  db_subnet_group_name                  = null
  dedicated_log_volume                  = false
  delete_automated_backups              = true
  deletion_protection                   = false
  domain                                = ""
  domain_auth_secret_arn                = ""
  domain_dns_ips                        = []
  domain_fqdn                           = ""
  domain_iam_role_name                  = ""
  domain_ou                             = ""
  enabled_cloudwatch_logs_exports       = []
  engine                                = "postgres"
  engine_lifecycle_support              = ""
  engine_version                        = "9.3.3"
  final_snapshot_identifier             = null
  iam_database_authentication_enabled   = false
  identifier                            = "acme-orders"
  identifier_prefix                     = ""
  instance_class                        = "db.t4g.micro"
  iops                                  = 0
  kms_key_id                            = ""
  license_model                         = "general-public-license"
  maintenance_window                    = "wed:06:38-wed:07:08"
  manage_master_user_password           = null
  master_user_secret_kms_key_id         = null
  max_allocated_storage                 = 0
  monitoring_interval                   = 0
  monitoring_role_arn                   = ""
  multi_az                              = false
  multi_tenant                          = false
  nchar_character_set_name              = ""
  network_type                          = ""
  option_group_name                     = "default:postgres-9-3"
  parameter_group_name                  = "default.postgres9.3"
  password                              = null # sensitive
  password_wo                           = null # sensitive write-only
  password_wo_version                   = null
  performance_insights_enabled          = false
  performance_insights_kms_key_id       = ""
  performance_insights_retention_period = 0
  port                                  = 5432
  publicly_accessible                   = false
  region                                = "us-east-1"
  replica_mode                          = ""
  replicate_source_db                   = ""
  skip_final_snapshot                   = true
  snapshot_identifier                   = null
  storage_encrypted                     = false
  storage_throughput                    = 0
  storage_type                          = "gp2"
  tags = {
    env     = "prod"
    service = "orders"
  }
  tags_all = {
    env     = "prod"
    service = "orders"
  }
  timezone                 = ""
  upgrade_storage_config   = null
  username                 = "app"
  vpc_security_group_ids   = ["sg-932b05b1502816738"]
  warning_event_categories = null
}

# __generated__ by OpenTofu
resource "aws_lambda_function" "f_acme_payments_webhook" {
  architectures                      = ["x86_64"]
  code_sha256                        = "hznHbmgfkAkjuQDJ3w73XPQh05yrtUZQxLmtGbanbYU="
  code_signing_config_arn            = ""
  description                        = ""
  filename                           = null
  function_name                      = "acme-payments-webhook"
  handler                            = "app.handler"
  image_uri                          = ""
  kms_key_arn                        = ""
  layers                             = []
  memory_size                        = 128
  package_type                       = "Zip"
  publish                            = null
  publish_to                         = null
  region                             = "us-east-1"
  replace_security_groups_on_destroy = null
  replacement_security_group_ids     = null
  reserved_concurrent_executions     = -1
  role                               = "arn:aws:iam::123456789012:role/acme-app"
  runtime                            = "python3.12"
  s3_bucket                          = null
  s3_key                             = null
  s3_object_version                  = null
  skip_destroy                       = false
  source_code_hash                   = ""
  source_kms_key_arn                 = ""
  tags = {
    env     = "prod"
    service = "payments"
  }
  tags_all = {
    env     = "prod"
    service = "payments"
  }
  timeout                              = 3
  use_resource_timeout_for_propagation = null
  environment {
    variables = {
      DB_PASSWORD = "acme-db-password-do-not-show"
      DB_URL      = "postgres://app:acme-db-password-do-not-show@acme-orders/orders"
    }
  }
  ephemeral_storage {
    size = 512
  }
  tracing_config {
    mode = "PassThrough"
  }
}

# __generated__ by OpenTofu
resource "aws_iam_role" "r_AWSServiceRoleForAutoScaling" {
  assume_role_policy = jsonencode({
    Statement = [{
      Action = ["sts:AssumeRole"]
      Effect = "Allow"
      Principal = {
        Service = ["autoscaling.amazonaws.com"]
      }
    }]
    Version = "2012-10-17"
  })
  description           = ""
  force_detach_policies = false
  max_session_duration  = 3600
  name                  = "AWSServiceRoleForAutoScaling"
  name_prefix           = ""
  path                  = "/aws-service-role/autoscaling.amazonaws.com/"
  permissions_boundary  = ""
  tags                  = {}
  tags_all              = {}
}

# __generated__ by OpenTofu
resource "aws_vpc" "vpc_fa48" {
  assign_generated_ipv6_cidr_block     = false
  cidr_block                           = "10.0.0.0/16"
  enable_dns_hostnames                 = false
  enable_dns_support                   = true
  enable_network_address_usage_metrics = false
  instance_tenancy                     = "default"
  ipv4_ipam_pool_id                    = null
  ipv4_netmask_length                  = null
  ipv6_cidr_block                      = ""
  ipv6_cidr_block_network_border_group = ""
  ipv6_ipam_pool_id                    = ""
  ipv6_netmask_length                  = 0
  region                               = "us-east-1"
  tags = {
    Name    = "acme-main"
    env     = "prod"
    service = "platform"
  }
  tags_all = {
    Name    = "acme-main"
    env     = "prod"
    service = "platform"
  }
}

# __generated__ by OpenTofu
resource "aws_vpc" "vpc_37c2" {
  assign_generated_ipv6_cidr_block     = false
  cidr_block                           = "172.31.0.0/16"
  enable_dns_hostnames                 = true
  enable_dns_support                   = true
  enable_network_address_usage_metrics = false
  instance_tenancy                     = "default"
  ipv4_ipam_pool_id                    = null
  ipv4_netmask_length                  = null
  ipv6_cidr_block                      = ""
  ipv6_cidr_block_network_border_group = ""
  ipv6_ipam_pool_id                    = ""
  ipv6_netmask_length                  = 0
  region                               = "us-east-1"
  tags                                 = {}
  tags_all                             = {}
}

# __generated__ by OpenTofu
resource "aws_instance" "i_1892" {
  ami                                  = "ami-12c6146b"
  associate_public_ip_address          = true
  availability_zone                    = "us-east-1a"
  disable_api_stop                     = false
  disable_api_termination              = false
  ebs_optimized                        = false
  enable_primary_ipv6                  = null
  force_destroy                        = false
  get_password_data                    = false
  hibernation                          = false
  host_id                              = ""
  host_resource_group_arn              = null
  iam_instance_profile                 = ""
  instance_initiated_shutdown_behavior = "stop"
  instance_type                        = "t3.micro"
  ipv6_address_count                   = 0
  ipv6_addresses                       = []
  key_name                             = ""
  monitoring                           = false
  placement_group                      = ""
  placement_group_id                   = ""
  placement_partition_number           = 0
  private_ip                           = "10.0.0.4"
  region                               = "us-east-1"
  secondary_private_ips                = []
  security_groups                      = []
  source_dest_check                    = true
  subnet_id                            = "subnet-67408f79b969ac95e"
  tags = {
    Name = "test-box-temp"
  }
  tags_all = {
    Name = "test-box-temp"
  }
  tenancy                     = "default"
  user_data                   = null
  user_data_base64            = null
  user_data_replace_on_change = null
  volume_tags                 = null
  vpc_security_group_ids      = ["sg-1c088526e3ebb8b73"]
  credit_specification {
    cpu_credits = "standard"
  }
  metadata_options {
    http_endpoint               = "enabled"
    http_protocol_ipv6          = "disabled"
    http_put_response_hop_limit = 1
    http_tokens                 = "optional"
    instance_metadata_tags      = "disabled"
  }
  primary_network_interface {
    network_interface_id = "eni-144a40c6f6807649c"
  }
  root_block_device {
    delete_on_termination = true
    encrypted             = false
    iops                  = 0
    kms_key_id            = ""
    tags                  = {}
    tags_all              = {}
    throughput            = 0
    volume_size           = 8
    volume_type           = "gp2"
  }
}

# __generated__ by OpenTofu
resource "aws_instance" "i_f54e" {
  ami                                  = "ami-12c6146b"
  associate_public_ip_address          = true
  availability_zone                    = "us-east-1b"
  disable_api_stop                     = false
  disable_api_termination              = false
  ebs_optimized                        = false
  enable_primary_ipv6                  = null
  force_destroy                        = false
  get_password_data                    = false
  hibernation                          = false
  host_id                              = ""
  host_resource_group_arn              = null
  iam_instance_profile                 = ""
  instance_initiated_shutdown_behavior = "stop"
  instance_type                        = "t3.micro"
  ipv6_address_count                   = 0
  ipv6_addresses                       = []
  key_name                             = ""
  monitoring                           = false
  placement_group                      = ""
  placement_group_id                   = ""
  placement_partition_number           = 0
  private_ip                           = "10.0.16.4"
  region                               = "us-east-1"
  secondary_private_ips                = []
  security_groups                      = []
  source_dest_check                    = true
  subnet_id                            = "subnet-0998fed8f01233796"
  tags = {
    Name  = "jenkins-old"
    owner = "bogdan"
  }
  tags_all = {
    Name  = "jenkins-old"
    owner = "bogdan"
  }
  tenancy                     = "default"
  user_data                   = null
  user_data_base64            = null
  user_data_replace_on_change = null
  volume_tags                 = null
  vpc_security_group_ids      = ["sg-5acfc26a472a4c76a"]
  credit_specification {
    cpu_credits = "standard"
  }
  metadata_options {
    http_endpoint               = "enabled"
    http_protocol_ipv6          = "disabled"
    http_put_response_hop_limit = 1
    http_tokens                 = "optional"
    instance_metadata_tags      = "disabled"
  }
  primary_network_interface {
    network_interface_id = "eni-d3858e3d921aaa574"
  }
  root_block_device {
    delete_on_termination = true
    encrypted             = false
    iops                  = 0
    kms_key_id            = ""
    tags                  = {}
    tags_all              = {}
    throughput            = 0
    volume_size           = 8
    volume_type           = "gp2"
  }
}

# __generated__ by OpenTofu
resource "aws_s3_bucket" "b_acme_terraform_state" {
  bucket              = "acme-terraform-state"
  bucket_namespace    = "global"
  bucket_prefix       = ""
  force_destroy       = false
  object_lock_enabled = false
  region              = "us-east-1"
  tags = {
    terraform = "true"
  }
  tags_all = {
    terraform = "true"
  }
}
