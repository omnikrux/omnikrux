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
  name   = "default"
  vpc_id = "vpc-6a8195675ea0737c2"
}

resource "aws_subnet" "subnet_82de" {
  availability_zone       = "us-east-1a"
  cidr_block              = "172.31.0.0/20"
  vpc_id                  = "vpc-6a8195675ea0737c2"
  map_public_ip_on_launch = true
}

resource "aws_subnet" "subnet_c95e" {
  availability_zone = "us-east-1a"
  cidr_block        = "10.0.0.0/20"
  tags = {
    Name = "acme-main-a"
  }
  vpc_id = "vpc-e808d803bd8b5fa48"
}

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
  name   = "default"
  vpc_id = "vpc-e808d803bd8b5fa48"
}

resource "aws_ebs_volume" "vol_3506" {
  availability_zone = "us-east-1b"
  size              = 8
  type              = "gp2"
}

resource "aws_subnet" "subnet_4ac9" {
  availability_zone       = "us-east-1b"
  cidr_block              = "172.31.16.0/20"
  vpc_id                  = "vpc-6a8195675ea0737c2"
  map_public_ip_on_launch = true
}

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
  name   = "launch-wizard-3"
  vpc_id = "vpc-e808d803bd8b5fa48"
}

resource "aws_ebs_volume" "vol_7037" {
  availability_zone = "us-east-1a"
  size              = 8
  type              = "gp2"
}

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
  name = "acme-app"
  path = "/"
}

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
  name = "acme-web"
  tags = {
    env     = "prod"
    service = "checkout"
  }
  vpc_id = "vpc-e808d803bd8b5fa48"
}

resource "aws_db_instance" "db_acme_orders" {
  allocated_storage = 20
  availability_zone = "us-east-1a"
  engine            = "postgres"
  engine_version    = "9.3.3"
  identifier        = "acme-orders"
  instance_class    = "db.t4g.micro"
  tags = {
    env     = "prod"
    service = "orders"
  }
  username               = "app"
  vpc_security_group_ids = ["sg-932b05b1502816738"]
  apply_immediately      = null
  skip_final_snapshot    = true
}

resource "aws_lambda_function" "f_acme_payments_webhook" {
  function_name = "acme-payments-webhook"
  handler       = "app.handler"
  role          = "arn:aws:iam::123456789012:role/acme-app"
  runtime       = "python3.12"
  tags = {
    env     = "prod"
    service = "payments"
  }
  environment {
    variables = {
      DB_PASSWORD = var.f_acme_payments_webhook__environment_variables_db_password
      DB_URL      = var.f_acme_payments_webhook__environment_variables_db_url
    }
  }
  publish  = null
  filename = "function.zip"
  lifecycle {
    ignore_changes = [filename]
  }
}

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
  name = "AWSServiceRoleForAutoScaling"
  path = "/aws-service-role/autoscaling.amazonaws.com/"
}

resource "aws_vpc" "vpc_fa48" {
  cidr_block = "10.0.0.0/16"
  tags = {
    Name    = "acme-main"
    env     = "prod"
    service = "platform"
  }
}

resource "aws_vpc" "vpc_37c2" {
  cidr_block = "172.31.0.0/16"
}

resource "aws_instance" "i_1892" {
  ami               = "ami-12c6146b"
  availability_zone = "us-east-1a"
  instance_type     = "t3.micro"
  subnet_id         = "subnet-67408f79b969ac95e"
  tags = {
    Name = "test-box-temp"
  }
  vpc_security_group_ids = ["sg-1c088526e3ebb8b73"]
}

resource "aws_instance" "i_f54e" {
  ami               = "ami-12c6146b"
  availability_zone = "us-east-1b"
  instance_type     = "t3.micro"
  subnet_id         = "subnet-0998fed8f01233796"
  tags = {
    Name  = "jenkins-old"
    owner = "bogdan"
  }
  vpc_security_group_ids = ["sg-5acfc26a472a4c76a"]
}

resource "aws_s3_bucket" "b_acme_terraform_state" {
  bucket = "acme-terraform-state"
  tags = {
    terraform = "true"
  }
}
