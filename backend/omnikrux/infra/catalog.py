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
    "microsoft.compute/virtualmachines": ("Virtual machines", "Compute"),
    "microsoft.compute/virtualmachinescalesets": ("Scale sets", "Compute"),
    "microsoft.compute/images": ("Images", "Compute"),
    "microsoft.compute/galleries": ("Compute galleries", "Compute"),
    "microsoft.compute/availabilitysets": ("Availability sets", "Compute"),
    "microsoft.compute/virtualmachines/extensions": ("VM extensions", "Compute"),
    "microsoft.compute/sshpublickeys": ("SSH public keys", "Compute"),
    "microsoft.containerservice/managedclusters": ("AKS clusters", "Containers"),
    "microsoft.containerservice/managedclusters/agentpools": ("AKS node pools", "Containers"),
    "microsoft.containerregistry/registries": ("Container registries", "Containers"),
    "microsoft.app/containerapps": ("Container apps", "Containers"),
    "microsoft.app/managedenvironments": ("Container Apps environments", "Containers"),
    "microsoft.containerinstance/containergroups": ("Container instances", "Containers"),
    "microsoft.web/sites": ("App Service and function apps", "Serverless"),
    "microsoft.web/serverfarms": ("App Service plans", "Serverless"),
    "microsoft.web/staticsites": ("Static web apps", "Serverless"),
    "microsoft.logic/workflows": ("Logic apps", "Serverless"),
    "microsoft.apimanagement/service": ("API Management services", "Serverless"),
    "microsoft.sql/servers": ("SQL servers", "Databases"),
    "microsoft.sql/servers/databases": ("SQL databases", "Databases"),
    "microsoft.dbforpostgresql/flexibleservers": ("PostgreSQL servers", "Databases"),
    "microsoft.dbformysql/flexibleservers": ("MySQL servers", "Databases"),
    "microsoft.documentdb/databaseaccounts": ("Cosmos DB accounts", "Databases"),
    "microsoft.cache/redis": ("Redis caches", "Databases"),
    "microsoft.storage/storageaccounts": ("Storage accounts", "Storage"),
    "microsoft.compute/disks": ("Managed disks", "Storage"),
    "microsoft.compute/snapshots": ("Disk snapshots", "Storage"),
    "microsoft.recoveryservices/vaults": ("Recovery Services vaults", "Storage"),
    "microsoft.dataprotection/backupvaults": ("Backup vaults", "Storage"),
    "microsoft.network/virtualnetworks": ("Virtual networks", "Networking"),
    "microsoft.network/networksecuritygroups": ("Network security groups", "Networking"),
    "microsoft.network/networkinterfaces": ("Network interfaces", "Networking"),
    "microsoft.network/publicipaddresses": ("Public IP addresses", "Networking"),
    "microsoft.network/loadbalancers": ("Load balancers", "Networking"),
    "microsoft.network/applicationgateways": ("Application gateways", "Networking"),
    "microsoft.network/natgateways": ("NAT gateways", "Networking"),
    "microsoft.network/routetables": ("Route tables", "Networking"),
    "microsoft.network/dnszones": ("DNS zones", "Networking"),
    "microsoft.network/privatednszones": ("Private DNS zones", "Networking"),
    "microsoft.network/privatednszones/virtualnetworklinks": ("Private DNS links", "Networking"),
    "microsoft.network/privateendpoints": ("Private endpoints", "Networking"),
    "microsoft.network/virtualnetworkgateways": ("VPN and ExpressRoute gateways", "Networking"),
    "microsoft.network/connections": ("Gateway connections", "Networking"),
    "microsoft.network/azurefirewalls": ("Azure firewalls", "Networking"),
    "microsoft.network/bastionhosts": ("Bastion hosts", "Networking"),
    "microsoft.network/frontdoors": ("Front Doors", "Networking"),
    "microsoft.cdn/profiles": ("Front Door and CDN profiles", "Networking"),
    "microsoft.servicebus/namespaces": ("Service Bus namespaces", "Messaging"),
    "microsoft.eventhub/namespaces": ("Event Hubs namespaces", "Messaging"),
    "microsoft.eventgrid/topics": ("Event Grid topics", "Messaging"),
    "microsoft.eventgrid/systemtopics": ("Event Grid system topics", "Messaging"),
    "microsoft.keyvault/vaults": ("Key vaults", "Security and identity"),
    "microsoft.managedidentity/userassignedidentities": (
        "Managed identities",
        "Security and identity",
    ),
    "microsoft.web/certificates": ("App Service certificates", "Security and identity"),
    "microsoft.certificateregistration/certificateorders": (
        "Certificate orders",
        "Security and identity",
    ),
    "microsoft.insights/components": ("Application Insights", "Monitoring"),
    "microsoft.operationalinsights/workspaces": ("Log Analytics workspaces", "Monitoring"),
    "microsoft.insights/metricalerts": ("Metric alerts", "Monitoring"),
    "microsoft.insights/actiongroups": ("Action groups", "Monitoring"),
    "microsoft.insights/scheduledqueryrules": ("Log search alerts", "Monitoring"),
    "microsoft.network/networkwatchers": ("Network watchers", "Monitoring"),
    "microsoft.alertsmanagement/smartdetectoralertrules": (
        "Smart detector alert rules",
        "Monitoring",
    ),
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

# Azure rows all say which resource group they are in
_RG = ("resource_group", "Resource group")
_FLEXIBLE = [
    ("name", "Name"),
    ("state", "State"),
    ("engine", "Engine"),
    ("class", "Class"),
    ("multi_az", "High availability"),
    ("storage", "Storage (GiB)"),
    ("endpoint", "Endpoint"),
    ("public", "Public"),
    ("backups", "Backups"),
]
_BALANCER = [
    ("name", "Name"),
    ("state", "State"),
    ("scheme", "Scheme"),
    ("dns", "Address"),
    ("listeners", "Listeners"),
    ("targets", "Targets"),
]
_CERTIFICATE = [
    ("name", "Name"),
    ("days_left", "Days left"),
    ("subject", "Subject"),
    ("state", "Status"),
]
_AZURE = {
    "compute/virtualmachines": [
        ("name", "Name"), ("state", "State"), ("instance_type", "Size"), ("zone", "Zone"),
        ("private_ip", "Private IP"), ("public_ip", "Public IP"),
        ("security_groups", "Security groups"), ("age", "Age"), ("owner", "Owner")],
    "compute/disks": [
        ("name", "Name"), ("state", "State"), ("size", "Size (GiB)"), ("volume_type", "Type"),
        ("encryption", "Encryption"), ("zone", "Zone"), ("attached_to", "Attached to")],
    "sql/servers": [
        ("name", "Name"), ("state", "State"), ("engine", "Engine"), ("endpoint", "Endpoint"),
        ("public", "Public")],
    "sql/servers/databases": [
        ("name", "Name"), ("state", "State"), ("engine", "Engine"), ("class", "Class"),
        ("storage", "Max size (GiB)"), ("endpoint", "Endpoint"), ("public", "Public")],
    "dbforpostgresql/flexibleservers": _FLEXIBLE,
    "dbformysql/flexibleservers": _FLEXIBLE,
    "storage/storageaccounts": [
        ("name", "Name"), ("region", "Region"), ("public", "Public"),
        ("encryption", "Encryption")],
    "network/networksecuritygroups": [
        ("name", "Name"), ("inbound", "Inbound"), ("open_to_internet", "Open to the internet"),
        ("attached_to", "Attached to")],
    "network/loadbalancers": _BALANCER,
    "network/applicationgateways": _BALANCER,
    "containerservice/managedclusters": [
        ("name", "Name"), ("state", "Status"), ("version", "Version"), ("endpoint", "API server"),
        ("node_groups", "Node pools"), ("nodes", "Nodes")],
    "containerservice/managedclusters/agentpools": [
        ("name", "Name"), ("state", "Status"), ("cluster", "Cluster"),
        ("instance_types", "VM size"), ("sizes", "Min, count, max"), ("nodes", "Nodes")],
    "web/certificates": _CERTIFICATE,
    "certificateregistration/certificateorders": _CERTIFICATE,
}  # fmt: skip
COLUMNS |= {f"microsoft.{type_}": [*cols, _RG] for type_, cols in _AZURE.items()}


def label(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[0]


def category(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[1]


def columns(type_: str) -> list[tuple[str, str]]:
    azure = type_.startswith("microsoft.")
    return COLUMNS.get(type_, [*GENERIC, _RG] if azure else GENERIC)
