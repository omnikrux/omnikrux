"""A fake AWS estate for moto, for building and checking discovery. Dev only: it lives under
tests/, so it never reaches the image.

    python -m tests.infra.estate http://127.0.0.1:5000 2000

`seed(endpoint, size)` makes about `size` resources over more than 40 types: a fixed core with
the names the screens are checked against (launch-wizard-3, test-box-temp, platform-prod,
platform-staging, jenkins-old, a CloudFormation stack, a Lambda holding a secret), then Acme
services spread over cheap types up to the size. It returns how many of each type there are then,
for the types it counts (not those AWS adds per instance, like disks and network cards)."""

import json
import sys
from collections import Counter
from itertools import cycle

import boto3

REGION = "us-east-1"
SECRET = "acme-db-password-do-not-show"  # the test proves this never reaches the DB or the API
SERVICES = ("checkout", "billing", "search", "catalog", "auth", "payments", "orders", "reports")
ENVS = ("prod", "staging", "dev")
OWNERS = ("ana", "bogdan", "chen", "dara")
TRUST = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action":
                    "sts:AssumeRole", "Principal": {"Service": "lambda.amazonaws.com"}}]})  # fmt: skip
POLICY = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
                     "Action": "s3:GetObject", "Resource": "*"}]})  # fmt: skip


class Estate:
    def __init__(self, endpoint: str, region: str = REGION):
        self.endpoint, self.region = endpoint, region
        self.made: Counter[str] = Counter()
        self.ec2 = self.client("ec2")

    def client(self, service: str):
        return boto3.client(service, endpoint_url=self.endpoint, region_name=self.region,
                            aws_access_key_id="testing", aws_secret_access_key="testing")  # fmt: skip

    def mark(self, type_: str, n: int = 1) -> None:
        self.made[type_] += n


def labels(i: int, tagged: bool = True) -> dict[str, str]:
    """Most resources carry service, env and owner; every fifth one carries nothing."""
    if not tagged or i % 5 == 4:
        return {}
    return {"service": SERVICES[i % len(SERVICES)], "env": ENVS[i % len(ENVS)],
            "owner": OWNERS[i % len(OWNERS)]}  # fmt: skip


def ec2_tags(kind: str, tags: dict[str, str]) -> list[dict]:
    pairs = [{"Key": k, "Value": v} for k, v in tags.items()]
    return [{"ResourceType": kind, "Tags": pairs}] if pairs else []


def _network(e: Estate) -> dict:
    vpc = e.ec2.create_vpc(CidrBlock="10.0.0.0/16", TagSpecifications=ec2_tags(
        "vpc", {"Name": "acme-main", "service": "platform", "env": "prod"}))["Vpc"]["VpcId"]  # fmt: skip
    subnets = [
        e.ec2.create_subnet(VpcId=vpc, CidrBlock=f"10.0.{n * 16}.0/20", AvailabilityZone=f"{e.region}{z}",
                            TagSpecifications=ec2_tags("subnet", {"Name": f"acme-main-{z}"})
                            )["Subnet"]["SubnetId"]
        for n, z in enumerate("abc")
    ]  # fmt: skip
    igw = e.ec2.create_internet_gateway()["InternetGateway"]["InternetGatewayId"]
    e.ec2.attach_internet_gateway(InternetGatewayId=igw, VpcId=vpc)
    table = e.ec2.create_route_table(VpcId=vpc)["RouteTable"]["RouteTableId"]
    e.ec2.create_route(RouteTableId=table, DestinationCidrBlock="0.0.0.0/0", GatewayId=igw)
    eip = e.ec2.allocate_address(Domain="vpc")["AllocationId"]
    e.ec2.allocate_address(Domain="vpc")  # one left unattached
    e.ec2.create_nat_gateway(SubnetId=subnets[0], AllocationId=eip)
    e.ec2.create_vpc_endpoint(VpcId=vpc, ServiceName=f"com.amazonaws.{e.region}.s3",
                              RouteTableIds=[table])  # fmt: skip
    tgw = e.ec2.create_transit_gateway(Description="acme-hub")["TransitGateway"]["TransitGatewayId"]
    e.ec2.create_transit_gateway_vpc_attachment(TransitGatewayId=tgw, VpcId=vpc,
                                                SubnetIds=subnets[:1])  # fmt: skip
    e.mark("ec2:security-group", 2)  # the default groups of the default VPC and of acme-main
    e.mark("ec2:natgateway")
    e.mark("ec2:elastic-ip", 2)
    e.mark("ec2:vpc-endpoint")
    e.mark("ec2:transit-gateway")
    e.mark("ec2:transit-gateway-attachment")
    return {"vpc": vpc, "subnets": subnets}


def _security_group(e: Estate, vpc: str, name: str, ports: list[int], tags=None) -> str:
    sg = e.ec2.create_security_group(GroupName=name, Description=name, VpcId=vpc,
                                     TagSpecifications=ec2_tags("security-group", tags or {})
                                     )["GroupId"]  # fmt: skip
    if ports:
        e.ec2.authorize_security_group_ingress(GroupId=sg, IpPermissions=[
            {"IpProtocol": "tcp", "FromPort": p, "ToPort": p,
             "IpRanges": [{"CidrIp": "0.0.0.0/0"}]} for p in ports])  # fmt: skip
    return sg


def _instance(e: Estate, subnet: str, sg: str, tags: dict, count: int = 1) -> list[str]:
    reply = e.ec2.run_instances(ImageId="ami-12c6146b", InstanceType="t3.micro", MinCount=count,
                                MaxCount=count, SubnetId=subnet, SecurityGroupIds=[sg],
                                TagSpecifications=ec2_tags("instance", tags))  # fmt: skip
    return [i["InstanceId"] for i in reply["Instances"]]


def _eks(e: Estate, net: dict, role: str, template: str) -> None:
    eks, asg = e.client("eks"), e.client("autoscaling")
    for name, version, nodes in (("platform-prod", "1.31", 3), ("platform-staging", "1.29", 2)):
        eks.create_cluster(name=name, version=version, roleArn=role,
                           resourcesVpcConfig={"subnetIds": net["subnets"],
                                               "endpointPublicAccess": True,
                                               "endpointPrivateAccess": False},
                           tags={"service": "platform", "env": name.split("-")[1]})  # fmt: skip
        eks.create_nodegroup(clusterName=name, nodegroupName="workers", nodeRole=role,
                             subnets=net["subnets"], instanceTypes=["t3.large"],
                             scalingConfig={"minSize": 1, "desiredSize": nodes, "maxSize": 5})  # fmt: skip
        # moto starts no nodes for a node group: the group's Auto Scaling group does here
        group = f"eks-workers-{name}"
        asg.create_auto_scaling_group(
            AutoScalingGroupName=group, MinSize=nodes, MaxSize=5, DesiredCapacity=nodes,
            LaunchTemplate={"LaunchTemplateId": template, "Version": "$Latest"},
            VPCZoneIdentifier=net["subnets"][0],
            Tags=[{"Key": k, "Value": v, "PropagateAtLaunch": True}
                  for k, v in (("eks:cluster-name", name), ("eks:nodegroup-name", "workers"))],
        )  # fmt: skip
        e.mark("eks:cluster")
        e.mark("eks:nodegroup")
        e.mark("autoscaling:autoScalingGroup")


def _core(e: Estate) -> dict:
    """Everything that shows one type each or a named case the screens are checked against."""
    net = _network(e)
    vpc, subnets = net["vpc"], net["subnets"]
    iam = e.client("iam")
    role = iam.create_role(RoleName="acme-app", AssumeRolePolicyDocument=TRUST)["Role"]["Arn"]
    iam.create_service_linked_role(AWSServiceName="autoscaling.amazonaws.com")
    iam.create_user(UserName="ci-deployer")
    iam.create_policy(PolicyName="acme-read-assets", PolicyDocument=POLICY)
    e.mark("iam:user")
    e.mark("iam:policy")

    wizard = _security_group(e, vpc, "launch-wizard-3", [22, 3389])
    web = _security_group(e, vpc, "acme-web", [443], {"service": "checkout", "env": "prod"})
    e.mark("ec2:security-group", 2)
    _instance(e, subnets[0], wizard, {"Name": "test-box-temp"})
    old = _instance(e, subnets[1], web, {"Name": "jenkins-old", "owner": "bogdan"})[0]
    e.ec2.stop_instances(InstanceIds=[old])
    e.ec2.create_volume(Size=100, AvailabilityZone=f"{e.region}a", VolumeType="gp3",
                        TagSpecifications=ec2_tags("volume", {"Name": "jenkins-old-data"}))  # fmt: skip
    root = e.ec2.describe_instances(InstanceIds=[old])["Reservations"][0]["Instances"][0]
    volume = root["BlockDeviceMappings"][0]["Ebs"]["VolumeId"]
    e.ec2.create_snapshot(VolumeId=volume, Description="jenkins-old before upgrade")
    e.ec2.create_image(InstanceId=old, Name="jenkins-old-golden")
    e.mark("ec2:snapshot", 2)  # create_image snapshots the root disk too
    e.mark("ec2:image")

    template = e.ec2.create_launch_template(LaunchTemplateName="acme-workers", LaunchTemplateData={
        "ImageId": "ami-12c6146b", "InstanceType": "t3.large"})["LaunchTemplate"]["LaunchTemplateId"]  # fmt: skip
    e.mark("ec2:launch-template")
    _eks(e, net, role, template)
    e.client("autoscaling").create_auto_scaling_group(
        AutoScalingGroupName="acme-batch", MinSize=2, MaxSize=4, DesiredCapacity=2,
        LaunchTemplate={"LaunchTemplateId": template, "Version": "$Latest"},
        VPCZoneIdentifier=subnets[1],
    )  # fmt: skip
    e.mark("autoscaling:autoScalingGroup")

    rds = e.client("rds")
    rds.create_db_instance(DBInstanceIdentifier="acme-orders", Engine="postgres",
                           DBInstanceClass="db.t4g.micro", AllocatedStorage=20,
                           MasterUsername="app", MasterUserPassword=SECRET,
                           PubliclyAccessible=False,
                           Tags=[{"Key": "service", "Value": "orders"},
                                 {"Key": "env", "Value": "prod"}])  # fmt: skip
    rds.create_db_cluster(DBClusterIdentifier="acme-reports", Engine="aurora-postgresql",
                          MasterUsername="app", MasterUserPassword=SECRET)  # fmt: skip
    e.mark("rds:db")
    e.mark("rds:cluster")
    lb = e.client("elbv2")
    # moto leaves out what AWS fills in by default (scheme, public access): the seeder says it
    made = lb.create_load_balancer(
        Name="acme-web", Subnets=subnets[:2], SecurityGroups=[web], Scheme="internet-facing"
    )["LoadBalancers"][0]
    lb.create_listener(LoadBalancerArn=made["LoadBalancerArn"], Protocol="HTTP", Port=80,
                       DefaultActions=[{"Type": "fixed-response", "FixedResponseConfig": {
                           "StatusCode": "200"}}])  # fmt: skip
    e.mark("elasticloadbalancing:loadbalancer")
    e.client("acm").request_certificate(DomainName="shop.acme.example")
    e.mark("acm:certificate")

    e.client("lambda").create_function(
        FunctionName="acme-payments-webhook", Runtime="python3.12", Role=role,
        Handler="app.handler", Code={"ZipFile": b"PK\x05\x06" + b"\x00" * 18},
        Environment={"Variables": {"DB_PASSWORD": SECRET, "DB_URL":
                     f"postgres://app:{SECRET}@acme-orders/orders"}},
        Tags={"service": "payments", "env": "prod"},
    )  # fmt: skip
    e.mark("lambda:function")
    ecs = e.client("ecs")
    ecs.create_cluster(clusterName="acme-apps")
    ecs.register_task_definition(family="acme-search", containerDefinitions=[{
        "name": "search", "image": "acme/search:1", "memory": 512,
        "environment": [{"name": "API_KEY", "value": SECRET}]}])  # fmt: skip
    ecs.create_service(cluster="acme-apps", serviceName="search", taskDefinition="acme-search",
                       desiredCount=1)  # fmt: skip
    e.mark("ecs:cluster")
    e.mark("ecs:task-definition")
    e.mark("ecs:service")
    e.client("elasticache").create_cache_cluster(CacheClusterId="acme-sessions", Engine="redis",
                                                 CacheNodeType="cache.t4g.micro",
                                                 NumCacheNodes=1)  # fmt: skip
    e.mark("elasticache:cluster")
    e.client("stepfunctions").create_state_machine(
        name="acme-refunds", roleArn=role,
        definition=json.dumps({"StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}}))  # fmt: skip
    e.mark("states:stateMachine")
    e.client("apigateway").create_rest_api(name="acme-public")
    e.client("apigatewayv2").create_api(Name="acme-mobile", ProtocolType="HTTP")
    e.mark("apigateway:restapis")
    e.mark("apigateway:apis")
    e.client("wafv2").create_web_acl(
        Name="acme-edge", Scope="REGIONAL", DefaultAction={"Allow": {}}, Rules=[],
        VisibilityConfig={"SampledRequestsEnabled": False, "CloudWatchMetricsEnabled": False,
                          "MetricName": "acme-edge"})  # fmt: skip
    e.mark("wafv2:webacl")
    e.client("secretsmanager").create_secret(Name="acme/orders/db", SecretString=SECRET)
    e.mark("secretsmanager:secret")
    e.client("efs").create_file_system(CreationToken="acme-uploads",
                                       Tags=[{"Key": "Name", "Value": "acme-uploads"}])  # fmt: skip
    e.mark("elasticfilesystem:file-system")
    backup = e.client("backup")
    backup.create_backup_vault(BackupVaultName="acme-vault")
    backup.create_backup_plan(BackupPlan={"BackupPlanName": "acme-nightly", "Rules": [{
        "RuleName": "nightly", "TargetBackupVaultName": "acme-vault",
        "ScheduleExpression": "cron(0 3 * * ? *)"}]})  # fmt: skip
    e.mark("backup:backup-vault")
    e.mark("backup:backup-plan")
    e.client("route53").create_hosted_zone(Name="acme.example", CallerReference="acme")
    e.mark("route53:hostedzone")
    e.client("cloudfront").create_distribution(DistributionConfig={
        "CallerReference": "acme-cdn", "Comment": "acme-cdn", "Enabled": True,
        "Origins": {"Quantity": 1, "Items": [{"Id": "web", "DomainName": "shop.acme.example",
                    "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443,
                                           "OriginProtocolPolicy": "https-only"}}]},
        "DefaultCacheBehavior": {"TargetOriginId": "web", "ViewerProtocolPolicy": "https-only",
                                 "MinTTL": 0}})  # fmt: skip
    e.mark("cloudfront:distribution")
    # another tool's: a CloudFormation stack's queue, a Terraform bucket
    e.client("sqs").create_queue(QueueName="acme-legacy-jobs",
                                 tags={"aws:cloudformation:stack-name": "acme-legacy"})  # fmt: skip
    s3 = e.client("s3")
    s3.create_bucket(Bucket="acme-terraform-state")
    s3.put_bucket_tagging(Bucket="acme-terraform-state",
                          Tagging={"TagSet": [{"Key": "terraform", "Value": "true"}]})  # fmt: skip
    e.mark("sqs:queue")
    e.mark("s3:bucket")
    return {"vpc": vpc, "subnets": subnets, "role": role, "web": web}


def _bulk(e: Estate, core: dict, room: int) -> None:
    """Acme resources over cheap types until about `room` more exist. An instance brings its
    root disk and network card, so it counts three."""
    makers = cycle(("instance", "queue", "topic", "log", "bucket", "table", "role", "volume",
                    "sg", "key", "alarm", "rule", "repo", "secret", "function"))  # fmt: skip
    i = 0
    while room > 0:
        kind = next(makers)
        tags = labels(i)
        name = f"acme-{tags.get('service', 'misc')}-{tags.get('env', 'x')}-{i}"
        pairs = [{"Key": k, "Value": v} for k, v in tags.items()]
        match kind:
            case "instance":
                _instance(e, core["subnets"][i % 3], core["web"], tags | {"Name": name})
                room -= 2
            case "queue":
                e.client("sqs").create_queue(QueueName=name, tags=tags)
                e.mark("sqs:queue")
            case "topic":
                e.client("sns").create_topic(Name=name, Tags=pairs)
                e.mark("sns:topic")
            case "log":
                e.client("logs").create_log_group(logGroupName=f"/acme/{name}", tags=tags)
                e.mark("logs:log-group")
            case "bucket":
                e.client("s3").create_bucket(Bucket=name)
                e.mark("s3:bucket")
            case "table":
                e.client("dynamodb").create_table(
                    TableName=name, BillingMode="PAY_PER_REQUEST",
                    KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                    AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}])  # fmt: skip
                e.mark("dynamodb:table")
            case "role":
                e.client("iam").create_role(RoleName=name, AssumeRolePolicyDocument=TRUST)
            case "volume":
                e.ec2.create_volume(Size=8 + i % 50, AvailabilityZone=f"{e.region}a",
                                    TagSpecifications=ec2_tags("volume", tags | {"Name": name}))  # fmt: skip
            case "sg":
                _security_group(e, core["vpc"], name, [443] if i % 2 else [], tags)
                e.mark("ec2:security-group")
            case "key":
                e.client("kms").create_key(Description=name, Tags=[
                    {"TagKey": k, "TagValue": v} for k, v in tags.items()])  # fmt: skip
                e.mark("kms:key")
            case "alarm":
                e.client("cloudwatch").put_metric_alarm(
                    AlarmName=name, MetricName="CPUUtilization", Namespace="AWS/EC2",
                    Statistic="Average", Period=300, EvaluationPeriods=1, Threshold=90,
                    ComparisonOperator="GreaterThanThreshold")  # fmt: skip
                e.mark("cloudwatch:alarm")
            case "rule":
                e.client("events").put_rule(Name=name, ScheduleExpression="rate(1 hour)")
                e.mark("events:rule")
            case "repo":
                e.client("ecr").create_repository(repositoryName=name)
                e.mark("ecr:repository")
            case "secret":
                e.client("secretsmanager").create_secret(Name=name, SecretString=SECRET)
                e.mark("secretsmanager:secret")
            case "function":
                e.client("lambda").create_function(
                    FunctionName=name, Runtime="python3.12", Role=core["role"],
                    Handler="app.handler", Code={"ZipFile": b"PK\x05\x06" + b"\x00" * 18},
                    Tags=tags)  # fmt: skip
                e.mark("lambda:function")
        room -= 1
        i += 1


CORE = 150  # about what `_core` makes, with the defaults AWS adds


def seed(endpoint: str, size: int = 2000, region: str = REGION) -> Counter[str]:
    estate = Estate(endpoint, region)
    core = _core(estate)
    _bulk(estate, core, max(size - CORE, 0))
    return estate.made


if __name__ == "__main__":
    made = seed(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 2000)
    print(f"{sum(made.values())} counted resources over {len(made)} types, more made by AWS")
