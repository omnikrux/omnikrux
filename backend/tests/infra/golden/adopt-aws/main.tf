# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.

resource "aws_instance" "web" {
  provider      = aws.eu_central_1_acc12345
  ami           = "ami-1"
  instance_type = "t3.small"
  subnet_id     = "subnet-1"
  tags          = { "owner" = "ops" }
}
