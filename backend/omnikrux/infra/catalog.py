"""What each cloud type is called and where it sits in the inventory. A type missing here goes
to Other under its own name: nothing a scan finds is ever dropped."""

CATEGORIES = ("Compute", "Containers", "Serverless", "Databases", "Storage", "Networking",
              "Messaging", "Security and identity", "Monitoring", "Other")  # fmt: skip

TYPES: dict[str, tuple[str, str]] = {
    "ec2:instance": ("EC2 instances", "Compute"),
    "ec2:launch-template": ("Launch templates", "Compute"),
    "ec2:image": ("AMIs", "Compute"),
    "autoscaling:autoScalingGroup": ("Auto Scaling groups", "Compute"),
    "eks:cluster": ("EKS clusters", "Containers"),
    "eks:nodegroup": ("EKS node groups", "Containers"),
    "ecs:cluster": ("ECS clusters", "Containers"),
    "ecs:service": ("ECS services", "Containers"),
    "ecs:task-definition": ("ECS task definitions", "Containers"),
    "ecr:repository": ("ECR repositories", "Containers"),
    "lambda:function": ("Lambda functions", "Serverless"),
    "states:stateMachine": ("Step Functions state machines", "Serverless"),
    "apigateway:restapis": ("API Gateway REST APIs", "Serverless"),
    "apigateway:apis": ("API Gateway HTTP APIs", "Serverless"),
    "rds:db": ("RDS databases", "Databases"),
    "rds:cluster": ("RDS clusters", "Databases"),
    "dynamodb:table": ("DynamoDB tables", "Databases"),
    "elasticache:cluster": ("ElastiCache clusters", "Databases"),
    "s3:bucket": ("S3 buckets", "Storage"),
    "ec2:volume": ("EBS volumes", "Storage"),
    "ec2:snapshot": ("EBS snapshots", "Storage"),
    "elasticfilesystem:file-system": ("EFS file systems", "Storage"),
    "backup:backup-plan": ("Backup plans", "Storage"),
    "backup:backup-vault": ("Backup vaults", "Storage"),
    "ec2:vpc": ("VPCs", "Networking"),
    "ec2:subnet": ("Subnets", "Networking"),
    "ec2:security-group": ("Security groups", "Networking"),
    "ec2:natgateway": ("NAT gateways", "Networking"),
    "ec2:elastic-ip": ("Elastic IPs", "Networking"),
    "ec2:internet-gateway": ("Internet gateways", "Networking"),
    "ec2:route-table": ("Route tables", "Networking"),
    "ec2:network-interface": ("Network interfaces", "Networking"),
    "ec2:vpc-endpoint": ("VPC endpoints", "Networking"),
    "ec2:transit-gateway": ("Transit Gateways", "Networking"),
    "ec2:transit-gateway-attachment": ("Transit Gateway attachments", "Networking"),
    "elasticloadbalancing:loadbalancer": ("Load balancers", "Networking"),
    "route53:hostedzone": ("Route 53 zones", "Networking"),
    "cloudfront:distribution": ("CloudFront distributions", "Networking"),
    "sqs:queue": ("SQS queues", "Messaging"),
    "sns:topic": ("SNS topics", "Messaging"),
    "events:rule": ("EventBridge rules", "Messaging"),
    "iam:role": ("IAM roles", "Security and identity"),
    "iam:user": ("IAM users", "Security and identity"),
    "iam:policy": ("IAM customer policies", "Security and identity"),
    "kms:key": ("KMS keys", "Security and identity"),
    "secretsmanager:secret": ("Secrets Manager secrets", "Security and identity"),
    "acm:certificate": ("Certificates", "Security and identity"),
    "wafv2:webacl": ("WAF web ACLs", "Security and identity"),
    "cloudwatch:alarm": ("CloudWatch alarms", "Monitoring"),
    "logs:log-group": ("CloudWatch log groups", "Monitoring"),
}

GENERIC = [("name", "Name"), ("native_id", "Id or ARN"), ("region", "Region"),
           ("account", "Account"), ("tags", "Tags"), ("created", "Created"), ("state", "State")]  # fmt: skip

# Typed columns; the reader fills `cells` with these keys, `age` and `days_left` are worked out
# when asked so they never go stale.
COLUMNS: dict[str, list[tuple[str, str]]] = {
    "ec2:instance": [("name", "Name"), ("state", "State"), ("instance_type", "Type"),
                     ("zone", "Zone"), ("private_ip", "Private IP"), ("public_ip", "Public IP"),
                     ("security_groups", "Security groups"), ("age", "Age"), ("owner", "Owner")],
    "ec2:volume": [("name", "Name"), ("state", "State"), ("size", "Size (GiB)"),
                   ("volume_type", "Type"), ("encrypted", "Encrypted"), ("zone", "Zone"),
                   ("attached_to", "Attached to")],
    "rds:db": [("name", "Name"), ("state", "State"), ("engine", "Engine"), ("class", "Class"),
               ("multi_az", "Multi-AZ"), ("storage", "Storage (GiB)"), ("endpoint", "Endpoint"),
               ("public", "Public"), ("backups", "Backups")],
    "rds:cluster": [("name", "Name"), ("state", "State"), ("engine", "Engine"),
                    ("multi_az", "Multi-AZ"), ("storage", "Storage (GiB)"),
                    ("endpoint", "Endpoint"), ("backups", "Backups")],
    "s3:bucket": [("name", "Name"), ("region", "Region"), ("public", "Public"),
                  ("versioning", "Versioning"), ("encryption", "Encryption")],
    "ec2:security-group": [("name", "Name"), ("inbound", "Inbound"),
                           ("open_to_internet", "Open to 0.0.0.0/0"),
                           ("attached_to", "Attached to")],
    "elasticloadbalancing:loadbalancer": [("name", "Name"), ("state", "State"),
                                          ("scheme", "Scheme"), ("dns", "DNS name"),
                                          ("listeners", "Listeners"), ("targets", "Targets")],
    "eks:cluster": [("name", "Name"), ("state", "Status"), ("version", "Version"),
                    ("endpoint", "Endpoint"), ("node_groups", "Node groups"), ("nodes", "Nodes")],
    "eks:nodegroup": [("name", "Name"), ("state", "Status"), ("cluster", "Cluster"),
                      ("instance_types", "Instance types"), ("sizes", "Min, desired, max"),
                      ("nodes", "Nodes")],
    "acm:certificate": [("name", "Domain"), ("days_left", "Days left"), ("in_use_by", "In use by"),
                        ("state", "Status")],
}  # fmt: skip


def label(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[0]


def category(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[1]


def columns(type_: str) -> list[tuple[str, str]]:
    return COLUMNS.get(type_, GENERIC)
