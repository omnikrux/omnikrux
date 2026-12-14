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
    "ec2:vpc-peering-connection": ("Peering", "Networking"),
    "microsoft.network/virtualnetworks/virtualnetworkpeerings": ("Peering", "Networking"),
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

_GCP = {
    "compute.googleapis.com/Instance": ("VM instances", "Compute"),
    "compute.googleapis.com/InstanceTemplate": ("Instance templates", "Compute"),
    "compute.googleapis.com/InstanceGroup": ("Instance groups", "Compute"),
    "compute.googleapis.com/InstanceGroupManager": ("Managed instance groups", "Compute"),
    "compute.googleapis.com/Image": ("Images", "Compute"),
    "container.googleapis.com/Cluster": ("GKE clusters", "Containers"),
    "container.googleapis.com/NodePool": ("GKE node pools", "Containers"),
    "artifactregistry.googleapis.com/Repository": ("Artifact Registry repositories", "Containers"),
    "run.googleapis.com/Service": ("Cloud Run services", "Serverless"),
    "cloudfunctions.googleapis.com/Function": ("Cloud Functions", "Serverless"),
    "cloudfunctions.googleapis.com/CloudFunction": ("Cloud Functions", "Serverless"),
    "cloudscheduler.googleapis.com/Job": ("Cloud Scheduler jobs", "Serverless"),
    "sqladmin.googleapis.com/Instance": ("Cloud SQL instances", "Databases"),
    "redis.googleapis.com/Instance": ("Memorystore for Redis", "Databases"),
    "spanner.googleapis.com/Instance": ("Spanner instances", "Databases"),
    "bigquery.googleapis.com/Dataset": ("BigQuery datasets", "Databases"),
    "firestore.googleapis.com/Database": ("Firestore databases", "Databases"),
    "storage.googleapis.com/Bucket": ("Cloud Storage buckets", "Storage"),
    "compute.googleapis.com/Disk": ("Persistent disks", "Storage"),
    "compute.googleapis.com/Snapshot": ("Disk snapshots", "Storage"),
    "file.googleapis.com/Instance": ("Filestore instances", "Storage"),
    "compute.googleapis.com/Network": ("VPC networks", "Networking"),
    "compute.googleapis.com/Subnetwork": ("Subnets", "Networking"),
    "compute.googleapis.com/Firewall": ("Firewall rules", "Networking"),
    "compute.googleapis.com/Router": ("Cloud Routers", "Networking"),
    "compute.googleapis.com/Address": ("IP addresses", "Networking"),
    "compute.googleapis.com/GlobalAddress": ("Global IP addresses", "Networking"),
    "compute.googleapis.com/ForwardingRule": ("Forwarding rules", "Networking"),
    "compute.googleapis.com/GlobalForwardingRule": ("Global forwarding rules", "Networking"),
    "compute.googleapis.com/BackendService": ("Backend services", "Networking"),
    "compute.googleapis.com/HealthCheck": ("Health checks", "Networking"),
    "compute.googleapis.com/UrlMap": ("URL maps", "Networking"),
    "compute.googleapis.com/TargetHttpsProxy": ("HTTPS proxies", "Networking"),
    "dns.googleapis.com/ManagedZone": ("Cloud DNS zones", "Networking"),
    "pubsub.googleapis.com/Topic": ("Pub/Sub topics", "Messaging"),
    "pubsub.googleapis.com/Subscription": ("Pub/Sub subscriptions", "Messaging"),
    "iam.googleapis.com/ServiceAccount": ("Service accounts", "Security and identity"),
    "iam.googleapis.com/Role": ("Custom roles", "Security and identity"),
    "cloudkms.googleapis.com/KeyRing": ("KMS key rings", "Security and identity"),
    "cloudkms.googleapis.com/CryptoKey": ("KMS keys", "Security and identity"),
    "secretmanager.googleapis.com/Secret": ("Secret Manager secrets", "Security and identity"),
    "certificatemanager.googleapis.com/Certificate": ("Certificates", "Security and identity"),
    "compute.googleapis.com/SslCertificate": ("SSL certificates", "Security and identity"),
    "logging.googleapis.com/LogSink": ("Log sinks", "Monitoring"),
    "logging.googleapis.com/LogBucket": ("Log buckets", "Monitoring"),
    "monitoring.googleapis.com/AlertPolicy": ("Alert policies", "Monitoring"),
}
TYPES |= _GCP
# Who holds a role in an Azure subscription; they live in Entra ID, not in Resource Graph
_ENTRA = {
    "entra:user": "Users with a role",
    "entra:group": "Groups with a role",
    "entra:serviceprincipal": "Service principals with a role",
    "entra:managedidentity": "Managed identities with a role",
}
TYPES |= {type_: (name, "Security and identity") for type_, name in _ENTRA.items()}
# Oracle Cloud resource types have no service prefix: Resource Search names them bare
_OCI = {
    "Instance": ("Compute instances", "Compute"),
    "Image": ("Custom images", "Compute"),
    "InstanceConfiguration": ("Instance configurations", "Compute"),
    "InstancePool": ("Instance pools", "Compute"),
    "ClustersCluster": ("OKE clusters", "Containers"),
    "NodePool": ("OKE node pools", "Containers"),
    "ContainerRepo": ("Container repositories", "Containers"),
    "FunctionsApplication": ("Functions applications", "Serverless"),
    "FunctionsFunction": ("Functions", "Serverless"),
    "AutonomousDatabase": ("Autonomous Databases", "Databases"),
    "DbSystem": ("DB systems", "Databases"),
    "MysqlDbSystem": ("MySQL HeatWave DB systems", "Databases"),
    "Bucket": ("Object Storage buckets", "Storage"),
    "Volume": ("Block volumes", "Storage"),
    "BootVolume": ("Boot volumes", "Storage"),
    "VolumeBackup": ("Block volume backups", "Storage"),
    "BootVolumeBackup": ("Boot volume backups", "Storage"),
    "FileSystem": ("File systems", "Storage"),
    "Vcn": ("VCNs", "Networking"),
    "Subnet": ("Subnets", "Networking"),
    "SecurityList": ("Security lists", "Networking"),
    "NetworkSecurityGroup": ("Network security groups", "Networking"),
    "RouteTable": ("Route tables", "Networking"),
    "InternetGateway": ("Internet gateways", "Networking"),
    "NatGateway": ("NAT gateways", "Networking"),
    "ServiceGateway": ("Service gateways", "Networking"),
    "Drg": ("Dynamic routing gateways", "Networking"),
    "DHCPOptions": ("DHCP options", "Networking"),
    "PublicIp": ("Reserved public IPs", "Networking"),
    "LoadBalancer": ("Load balancers", "Networking"),
    "NetworkLoadBalancer": ("Network load balancers", "Networking"),
    "CustomerDnsZone": ("DNS zones", "Networking"),
    "OnsTopic": ("Notification topics", "Messaging"),
    "Stream": ("Streams", "Messaging"),
    "Compartment": ("Compartments", "Security and identity"),
    "User": ("Users", "Security and identity"),
    "Group": ("Groups", "Security and identity"),
    "DynamicGroup": ("Dynamic groups", "Security and identity"),
    "Policy": ("Policies", "Security and identity"),
    "TagNamespace": ("Tag namespaces", "Security and identity"),
    "Vault": ("Vaults", "Security and identity"),
    "Key": ("Vault keys", "Security and identity"),
    "VaultSecret": ("Vault secrets", "Security and identity"),
    "Certificate": ("Certificates", "Security and identity"),
    "LogGroup": ("Log groups", "Monitoring"),
    "Alarm": ("Alarms", "Monitoring"),
}
TYPES |= _OCI
TYPES |= {
    "vsphere:host": ("Hosts", "Compute"),
    "vsphere:cluster": ("Compute clusters", "Compute"),
    "vsphere:vm": ("Virtual machines", "Compute"),
    "vsphere:disk": ("VM disks", "Storage"),
    "vsphere:datastore": ("Datastores", "Storage"),
    "vsphere:switch": ("Distributed switches", "Networking"),
    "vsphere:portgroup": ("Distributed port groups", "Networking"),
    "vsphere:network": ("Standard port groups", "Networking"),
    "pve:node": ("Nodes", "Compute"),
    "pve:vm": ("Virtual machines", "Compute"),
    "pve:container": ("Containers", "Compute"),
    "pve:disk": ("VM disks", "Storage"),
    "pve:storage": ("Storage", "Storage"),
    "pve:vnet": ("SDN networks", "Networking"),
    "pve:subnet": ("Subnets", "Networking"),
    "pve:bridge": ("Bridges", "Networking"),
    "pve:cluster_firewall": ("Cluster firewall", "Networking"),
    "pve:security_group": ("Security groups", "Networking"),
    "pve:vm_firewall": ("Guest firewalls", "Networking"),
    "pve:backup_job": ("Backup jobs", "Storage"),
    "hcloud:server": ("Servers", "Compute"),
    "hcloud:image": ("Snapshots and backups", "Compute"),
    "hcloud:placement_group": ("Placement groups", "Compute"),
    "hcloud:ssh_key": ("SSH keys", "Security and identity"),
    "hcloud:volume": ("Volumes", "Storage"),
    "hcloud:network": ("Networks", "Networking"),
    "hcloud:subnet": ("Subnets", "Networking"),
    "hcloud:firewall": ("Firewalls", "Networking"),
    "hcloud:floating_ip": ("Floating IPs", "Networking"),
    "hcloud:primary_ip": ("Primary IPs", "Networking"),
    "hcloud:load_balancer": ("Load balancers", "Networking"),
    "hcloud:lb_service": ("Load balancer services", "Networking"),
    "hcloud:lb_target": ("Load balancer targets", "Networking"),
    "hcloud:certificate": ("Certificates", "Security and identity"),
    "hcloud:uploaded_certificate": ("Uploaded certificates", "Security and identity"),
}
TYPES |= {
    "do:droplet": ("Droplets", "Compute"),
    "do:kubernetes": ("Kubernetes clusters", "Compute"),
    "do:snapshot": ("Snapshots", "Compute"),
    "do:ssh_key": ("SSH keys", "Security and identity"),
    "do:volume": ("Volumes", "Storage"),
    "spaces:bucket": ("Spaces buckets", "Storage"),
    "do:database": ("Database clusters", "Databases"),
    "do:vpc": ("VPC networks", "Networking"),
    "do:firewall": ("Firewalls", "Networking"),
    "do:reserved_ip": ("Reserved IPs", "Networking"),
    "do:load_balancer": ("Load balancers", "Networking"),
    "do:domain": ("Domains", "Networking"),
    "do:record": ("DNS records", "Networking"),
    "do:certificate": ("Certificates", "Security and identity"),
    "do:uploaded_certificate": ("Uploaded certificates", "Security and identity"),
    "cf:zone": ("DNS zones", "Networking"),
    "cf:record": ("DNS records", "Networking"),
    "cf:certificate": ("Certificates", "Security and identity"),
    "cf:universal_certificate": ("Universal certificates", "Security and identity"),
    "r2:bucket": ("R2 buckets", "Storage"),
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
    "s3:bucket": [("name", "Name"), ("region", "Region"), ("public", "Public")],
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

# Google Cloud rows all say which project they are in
_PROJECT = ("project", "Project")
_GOOGLE = {
    "compute.googleapis.com/Instance": COLUMNS["ec2:instance"][:6]
    + [("security_groups", "Network tags"), ("age", "Age"), ("owner", "Owner")],
    "compute.googleapis.com/Disk": _AZURE["compute/disks"],
    "sqladmin.googleapis.com/Instance": _FLEXIBLE,
    "storage.googleapis.com/Bucket": COLUMNS["s3:bucket"],
    "compute.googleapis.com/Firewall": [
        ("name", "Name"), ("inbound", "Inbound"), ("open_to_internet", "Open to the internet"),
        ("attached_to", "Applies to")],
    "compute.googleapis.com/ForwardingRule": _BALANCER,
    "compute.googleapis.com/GlobalForwardingRule": _BALANCER,
    "container.googleapis.com/Cluster": COLUMNS["eks:cluster"][:4]
    + [("node_groups", "Node pools"), ("nodes", "Nodes")],
    "container.googleapis.com/NodePool": [
        ("name", "Name"), ("state", "Status"), ("cluster", "Cluster"),
        ("instance_types", "Machine type"), ("sizes", "Min, count, max"), ("nodes", "Nodes")],
    "certificatemanager.googleapis.com/Certificate": _CERTIFICATE,
    "compute.googleapis.com/SslCertificate": _CERTIFICATE,
}  # fmt: skip
COLUMNS |= {type_: [*cols, _PROJECT] for type_, cols in _GOOGLE.items()}

# Oracle Cloud rows all say which compartment they are in
_COMPARTMENT = ("compartment", "Compartment")
_ORACLE = {
    "Instance": [("name", "Name"), ("state", "State"), ("instance_type", "Shape"),
                 ("zone", "Availability domain"), ("age", "Age"), ("owner", "Owner")],
    "Volume": _AZURE["compute/disks"],
    "BootVolume": _AZURE["compute/disks"],
    "AutonomousDatabase": _FLEXIBLE,
    "MysqlDbSystem": _FLEXIBLE,
    "DbSystem": _FLEXIBLE,
    "Bucket": COLUMNS["s3:bucket"],
    "SecurityList": _AZURE["network/networksecuritygroups"],
    "LoadBalancer": _BALANCER,
    "ClustersCluster": COLUMNS["eks:cluster"][:4],
    "User": GENERIC,
    "Group": [*GENERIC, ("grants", "Policy statements")],
    "DynamicGroup": [*GENERIC, ("grants", "Policy statements")],
}  # fmt: skip
COLUMNS |= {type_: [*cols, _COMPARTMENT] for type_, cols in _ORACLE.items()}
COLUMNS |= {type_: [*GENERIC, ("roles", "Roles")] for type_ in _ENTRA}


# Proxmox: one server or cluster per account
_PVE_VM = [("name", "Name"), ("state", "State"), ("instance_type", "Size"), ("node", "Node"),
           ("private_ip", "Addresses")]  # fmt: skip
COLUMNS |= {
    "pve:vm": _PVE_VM + [("security_groups", "Firewall")],
    "pve:container": _PVE_VM,
    "pve:disk": [("name", "Name"), ("size", "Size (GiB)"), ("volume_type", "Storage"),
                 ("attached_to", "Attached to"), ("node", "Node")],
    "pve:vnet": [("name", "Name"), ("vpc", "Zone"), ("cidr", "Address range")],
    "pve:subnet": [("name", "Name"), ("cidr", "Address range")],
    "pve:bridge": [("name", "Name"), ("cidr", "Address"), ("node", "Node")],
    "pve:security_group": _AZURE["network/networksecuritygroups"],
    "pve:cluster_firewall": _AZURE["network/networksecuritygroups"],
    "pve:vm_firewall": _AZURE["network/networksecuritygroups"],
}  # fmt: skip


# VMware: one vCenter per account, a datacenter per region
COLUMNS |= {
    "vsphere:vm": [("name", "Name"), ("state", "State"), ("instance_type", "Size"),
                   ("node", "Host"), ("private_ip", "Addresses"), ("snapshots", "Snapshots")],
    "vsphere:disk": [("name", "Name"), ("size", "Size (GiB)"), ("volume_type", "Datastore"),
                     ("attached_to", "Attached to")],
    "vsphere:portgroup": [("name", "Name"), ("vlan", "VLAN"), ("path", "Inventory path")],
    "vsphere:network": [("name", "Name"), ("path", "Inventory path")],
    "vsphere:switch": [("name", "Name"), ("vpc", "Switch UUID")],
    "vsphere:datastore": [("name", "Name"), ("volume_type", "Type"), ("size", "Size (GiB)"),
                          ("free", "Free (GiB)")],
    "vsphere:host": [("name", "Name"), ("state", "State"), ("instance_type", "Hardware")],
    "vsphere:cluster": [("name", "Name"), ("resource_pool", "Resource pool ID")],
}  # fmt: skip


# Hetzner Cloud: one project per account, so no column says which
COLUMNS |= {
    "hcloud:server": COLUMNS["ec2:instance"],
    "hcloud:volume": [("name", "Name"), ("state", "State"), ("size", "Size (GiB)"),
                      ("volume_type", "Format"), ("zone", "Location"),
                      ("attached_to", "Attached to")],
    "hcloud:firewall": _AZURE["network/networksecuritygroups"],
    "hcloud:load_balancer": _BALANCER,
    "hcloud:certificate": _CERTIFICATE,
}  # fmt: skip


# DigitalOcean: one team per account, so no column says which
COLUMNS |= {
    "do:droplet": COLUMNS["ec2:instance"],
    "do:volume": COLUMNS["hcloud:volume"],
    "do:firewall": _AZURE["network/networksecuritygroups"],
    "do:load_balancer": _BALANCER,
    "do:certificate": _CERTIFICATE,
    "do:database": [
        ("name", "Name"),
        ("state", "State"),
        ("engine", "Engine"),
        ("class", "Size"),
        ("storage", "Storage (GiB)"),
    ],
    "spaces:bucket": COLUMNS["s3:bucket"],
}


# Cloudflare: one account per login, so no column says which
COLUMNS |= {
    "cf:zone": [
        ("name", "Name"),
        ("state", "Status"),
        ("plan", "Plan"),
        ("dnssec", "DNSSEC"),
        ("name_servers", "Name servers"),
    ],
    "cf:record": [("name", "Name"), ("value", "Value"), ("proxied", "Proxied")],
    "cf:certificate": _CERTIFICATE,
    "cf:universal_certificate": _CERTIFICATE,
    "r2:bucket": [
        ("name", "Name"),
        ("region", "Location"),
        ("jurisdiction", "Jurisdiction"),
        ("public", "Public"),
    ],
}


def label(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[0]


def category(type_: str) -> str:
    return TYPES.get(type_, (type_, "Other"))[1]


def columns(type_: str) -> list[tuple[str, str]]:
    if type_.startswith("microsoft."):
        return COLUMNS.get(type_, [*GENERIC, _RG])
    if ".googleapis.com/" in type_:
        return COLUMNS.get(type_, [*GENERIC, _PROJECT])
    if type_[:1].isupper():  # only Oracle Cloud types start with a capital
        return COLUMNS.get(type_, [*GENERIC, _COMPARTMENT])
    return COLUMNS.get(type_, GENERIC)
