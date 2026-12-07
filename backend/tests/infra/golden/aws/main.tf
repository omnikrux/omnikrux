# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "aws_vpc" "net" {
  provider             = aws.eu_central_1_acc12345
  cidr_block           = "10.0.0.0/16"
  enable_dns_hostnames = true
  tags                 = { "Name" = "shop-staging-net", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_subnet" "net__front" {
  provider                = aws.eu_central_1_acc12345
  vpc_id                  = aws_vpc.net.id
  cidr_block              = "10.0.1.0/24"
  availability_zone       = "eu-central-1a"
  map_public_ip_on_launch = true
  tags                    = { "Name" = "shop-staging-net-front", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_subnet" "net__back" {
  provider                = aws.eu_central_1_acc12345
  vpc_id                  = aws_vpc.net.id
  cidr_block              = "10.0.2.0/24"
  availability_zone       = "eu-central-1b"
  map_public_ip_on_launch = false
  tags                    = { "Name" = "shop-staging-net-back", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_internet_gateway" "net" {
  provider = aws.eu_central_1_acc12345
  vpc_id   = aws_vpc.net.id
  tags     = { "Name" = "shop-staging-net", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_route_table" "net" {
  provider = aws.eu_central_1_acc12345
  vpc_id   = aws_vpc.net.id
  tags     = { "Name" = "shop-staging-net", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.net.id
  }
}

resource "aws_route_table_association" "net__front" {
  provider       = aws.eu_central_1_acc12345
  subnet_id      = aws_subnet.net__front.id
  route_table_id = aws_route_table.net.id
}

resource "aws_security_group" "web_fw" {
  provider = aws.eu_central_1_acc12345
  name     = "shop-staging-web-fw"
  vpc_id   = aws_vpc.net.id
  tags     = { "Name" = "shop-staging-web-fw", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  ingress {
    protocol    = "tcp"
    from_port   = 443
    to_port     = 443
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    protocol    = "tcp"
    from_port   = 8000
    to_port     = 8100
    cidr_blocks = ["10.0.0.0/16"]
  }

  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "web" {
  provider                    = aws.eu_central_1_acc12345
  ami                         = "ami-0abc"
  instance_type               = "t3.small"
  subnet_id                   = aws_subnet.net__front.id
  vpc_security_group_ids      = [aws_security_group.web_fw.id]
  associate_public_ip_address = true
  tags                        = { "Name" = "shop-staging-web", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  root_block_device {
    volume_size = 30
    encrypted   = true
  }
}

resource "aws_ebs_volume" "data" {
  provider          = aws.eu_central_1_acc12345
  availability_zone = aws_instance.web.availability_zone
  size              = 100
  type              = "gp3"
  encrypted         = true
  final_snapshot    = true
  tags              = { "Name" = "shop-staging-data", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_volume_attachment" "data" {
  provider    = aws.eu_central_1_acc12345
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.data.id
  instance_id = aws_instance.web.id
}

resource "aws_db_subnet_group" "db" {
  provider   = aws.eu_central_1_acc12345
  name       = "shop-staging-db"
  subnet_ids = [aws_subnet.net__back.id, aws_subnet.net__front.id]
  tags       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_db_instance" "db" {
  provider                  = aws.eu_central_1_acc12345
  identifier                = "shop-staging-db"
  engine                    = "postgres"
  engine_version            = "16"
  instance_class            = "db.t4g.micro"
  allocated_storage         = 50
  backup_retention_period   = 7
  publicly_accessible       = false
  storage_encrypted         = true
  username                  = "omnikrux"
  password                  = var.db__password
  db_subnet_group_name      = aws_db_subnet_group.db.name
  vpc_security_group_ids    = [aws_security_group.web_fw.id]
  skip_final_snapshot       = false
  final_snapshot_identifier = "shop-staging-db-final"
  tags                      = { "Name" = "shop-staging-db", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_s3_bucket" "files" {
  provider = aws.eu_central_1_acc12345
  bucket   = "shop-staging-files"
  tags     = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_s3_bucket_public_access_block" "files" {
  provider                = aws.eu_central_1_acc12345
  bucket                  = aws_s3_bucket.files.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "files" {
  provider = aws.eu_central_1_acc12345
  bucket   = aws_s3_bucket.files.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "files" {
  provider = aws.eu_central_1_acc12345
  bucket   = aws_s3_bucket.files.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_acm_certificate" "cert" {
  provider          = aws.eu_central_1_acc12345
  domain_name       = "shop.example.com"
  validation_method = "DNS"
  tags              = { "Name" = "shop-staging-cert", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_lb" "front" {
  provider           = aws.eu_central_1_acc12345
  name               = "shop-staging-front"
  load_balancer_type = "application"
  subnets            = [aws_subnet.net__front.id, aws_subnet.net__back.id]
  security_groups    = [aws_security_group.web_fw.id]
  tags               = { "Name" = "shop-staging-front", "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_lb_target_group" "front__80" {
  provider = aws.eu_central_1_acc12345
  name     = "shop-staging-front-80"
  port     = 80
  protocol = "HTTP"
  vpc_id   = aws_vpc.net.id
  tags     = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_lb_listener" "front__80" {
  provider          = aws.eu_central_1_acc12345
  load_balancer_arn = aws_lb.front.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.front__80.arn
  }
}

resource "aws_lb_target_group_attachment" "front__80_web" {
  provider         = aws.eu_central_1_acc12345
  target_group_arn = aws_lb_target_group.front__80.arn
  target_id        = aws_instance.web.id
  port             = 80
}

resource "aws_lb_target_group" "front__443" {
  provider = aws.eu_central_1_acc12345
  name     = "shop-staging-front-443"
  port     = 80
  protocol = "HTTP"
  vpc_id   = aws_vpc.net.id
  tags     = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_lb_listener" "front__443" {
  provider          = aws.eu_central_1_acc12345
  load_balancer_arn = aws_lb.front.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = aws_acm_certificate.cert.arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.front__443.arn
  }
}

resource "aws_lb_target_group_attachment" "front__443_web" {
  provider         = aws.eu_central_1_acc12345
  target_group_arn = aws_lb_target_group.front__443.arn
  target_id        = aws_instance.web.id
  port             = 80
}

resource "aws_route53_zone" "zone" {
  provider = aws.eu_central_1_acc12345
  name     = "example.com"
  tags     = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }
}

resource "aws_route53_record" "zone__shop_A" {
  provider = aws.eu_central_1_acc12345
  zone_id  = aws_route53_zone.zone.zone_id
  name     = "shop"
  type     = "A"
  ttl      = 300
  records  = ["192.0.2.10"]
}

resource "aws_iam_role" "cluster__cluster" {
  provider           = aws.eu_central_1_acc12345
  name               = "shop-staging-cluster-cluster"
  assume_role_policy = "{\"Version\": \"2012-10-17\", \"Statement\": [{\"Effect\": \"Allow\", \"Principal\": {\"Service\": \"eks.amazonaws.com\"}, \"Action\": \"sts:AssumeRole\"}]}"
}

resource "aws_iam_role_policy_attachment" "cluster__cluster_AmazonEKSClusterPolicy" {
  provider   = aws.eu_central_1_acc12345
  role       = aws_iam_role.cluster__cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_eks_cluster" "cluster" {
  provider   = aws.eu_central_1_acc12345
  name       = "shop-staging-cluster"
  version    = "1.33"
  role_arn   = aws_iam_role.cluster__cluster.arn
  depends_on = [aws_iam_role_policy_attachment.cluster__cluster_AmazonEKSClusterPolicy]
  tags       = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  vpc_config {
    subnet_ids = [aws_subnet.net__front.id, aws_subnet.net__back.id]
  }
}

resource "aws_iam_role" "cluster__nodes" {
  provider           = aws.eu_central_1_acc12345
  name               = "shop-staging-cluster-nodes"
  assume_role_policy = "{\"Version\": \"2012-10-17\", \"Statement\": [{\"Effect\": \"Allow\", \"Principal\": {\"Service\": \"ec2.amazonaws.com\"}, \"Action\": \"sts:AssumeRole\"}]}"
}

resource "aws_iam_role_policy_attachment" "cluster__nodes_AmazonEKSWorkerNodePolicy" {
  provider   = aws.eu_central_1_acc12345
  role       = aws_iam_role.cluster__nodes.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy"
}

resource "aws_iam_role_policy_attachment" "cluster__nodes_AmazonEKS_CNI_Policy" {
  provider   = aws.eu_central_1_acc12345
  role       = aws_iam_role.cluster__nodes.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy"
}

resource "aws_iam_role_policy_attachment" "cluster__nodes_AmazonEC2ContainerRegistryReadOnly" {
  provider   = aws.eu_central_1_acc12345
  role       = aws_iam_role.cluster__nodes.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

resource "aws_eks_node_group" "cluster__main" {
  provider        = aws.eu_central_1_acc12345
  cluster_name    = aws_eks_cluster.cluster.name
  node_group_name = "main"
  node_role_arn   = aws_iam_role.cluster__nodes.arn
  subnet_ids      = [aws_subnet.net__front.id, aws_subnet.net__back.id]
  instance_types  = ["t3.medium"]
  depends_on      = [aws_iam_role_policy_attachment.cluster__nodes_AmazonEKSWorkerNodePolicy, aws_iam_role_policy_attachment.cluster__nodes_AmazonEKS_CNI_Policy, aws_iam_role_policy_attachment.cluster__nodes_AmazonEC2ContainerRegistryReadOnly]
  tags            = { "service" = "shop", "environment" = "staging", "managed-by" = "omnikrux" }

  scaling_config {
    min_size     = 1
    max_size     = 3
    desired_size = 1
  }
}
